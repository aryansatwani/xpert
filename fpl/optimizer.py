"""Squad optimiser (MILP, HiGHS via PuLP).

Chooses transfers made now and the squad that is then held for the whole horizon, maximising
weighted expected points of the starting XI + captain each gameweek (+ a small bench weight),
minus 4 points per transfer beyond the free transfers.
"""
import pulp

FORMATION = {"GKP": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
SQUAD = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
BENCH_WEIGHT = 0.1
POOL_PER_POS = {"GKP": 12, "DEF": 30, "MID": 35, "FWD": 20}


CHIP_POOL = {"GKP": 6, "DEF": 16, "MID": 18, "FWD": 10}


def _pool(players, squad_ids, weights, locked=(), banned=(), sizes=None):
    def score(p):
        return sum(x * w for x, w in zip(p["xp"], weights))
    pool = {p["id"]: p for p in players if p["id"] in squad_ids or p["id"] in locked}
    for pos, n in (sizes or POOL_PER_POS).items():
        cands = [p for p in players if p["pos"] == pos and p["status"] != "u" and p["id"] not in banned]
        for p in sorted(cands, key=score, reverse=True)[:n]:
            pool.setdefault(p["id"], p)
    return list(pool.values())


def optimise(players, squad_ids, sell_prices, bank, free_transfers, weights,
             max_transfers=None, hit_cost=4, locked=(), banned=(), bench_weight=BENCH_WEIGHT, pool_sizes=None,
             team_limit=3, exact_transfers=False, split=None):
    """
    squad_ids: current 15 element ids; sell_prices: {id: selling price in tenths}; bank in tenths.
    weights: one per projected GW; GWs with weight 0 are ignored (lets chips evaluate single weeks).
    bench_weight: 1.0 simulates Bench Boost (bench points count fully).
    exact_transfers: make exactly max_transfers transfers (scenario cards), not up to that many.
    split: {"ids": {player id: day}, "bonus": points} rewards a squad holding players from these ids on two different days
           (UCL keepers: start the day-1 keeper and switch to the day-2 one if he blanks), in the first projected week.
    Returns dict with transfers, xi/captain per GW and objective.
    """
    squad_ids = set(squad_ids)
    pool = _pool(players, squad_ids, weights, locked, banned, pool_sizes)
    T = [t for t, w in enumerate(weights) if w > 0]
    prob = pulp.LpProblem("fpl", pulp.LpMaximize)
    x = {p["id"]: pulp.LpVariable(f"x_{p['id']}", cat="Binary") for p in pool}
    s = {(p["id"], t): pulp.LpVariable(f"s_{p['id']}_{t}", cat="Binary") for p in pool for t in T}
    c = {(p["id"], t): pulp.LpVariable(f"c_{p['id']}_{t}", cat="Binary") for p in pool for t in T}
    hits = pulp.LpVariable("hits", lowBound=0, cat="Integer")

    def cost(p):
        return sell_prices.get(p["id"], p["now_cost"]) if p["id"] in squad_ids else p["now_cost"]

    transfers_in = pulp.lpSum(x[p["id"]] for p in pool if p["id"] not in squad_ids)

    prob += (
        pulp.lpSum(weights[t] * p["xp"][t] * (s[p["id"], t] + c[p["id"], t]
                                              + bench_weight * (x[p["id"]] - s[p["id"], t]))
                   for p in pool for t in T)
        - hit_cost * hits
    )
    prob += pulp.lpSum(cost(p) * x[p["id"]] for p in pool) <= bank + sum(
        sell_prices.get(i, 0) for i in squad_ids)
    for pos, n in SQUAD.items():
        prob += pulp.lpSum(x[p["id"]] for p in pool if p["pos"] == pos) == n
    for team in {p["team"] for p in pool}:
        prob += pulp.lpSum(x[p["id"]] for p in pool if p["team"] == team) <= team_limit
    prob += hits >= transfers_in - free_transfers
    if max_transfers is not None:
        if exact_transfers:
            prob += transfers_in == max_transfers
        else:
            prob += transfers_in <= max_transfers
    for i in locked:
        if i in x:
            prob += x[i] == 1
    for i in banned:
        if i in x and i not in squad_ids:
            prob += x[i] == 0
    if split and split.get("bonus"):
        y = pulp.LpVariable("split", cat="Binary")
        for d in (1, 2):
            prob += y <= pulp.lpSum(x[p["id"]] for p in pool if split["ids"].get(p["id"]) == d)
        prob.setObjective(prob.objective + split["bonus"] * weights[T[0]] * y)
    for t in T:
        prob += pulp.lpSum(s[p["id"], t] for p in pool) == 11
        prob += pulp.lpSum(c[p["id"], t] for p in pool) == 1
        for pos, (lo, hi) in FORMATION.items():
            n = pulp.lpSum(s[p["id"], t] for p in pool if p["pos"] == pos)
            prob += n >= lo
            prob += n <= hi
        for p in pool:
            prob += s[p["id"], t] <= x[p["id"]]
            prob += c[p["id"], t] <= s[p["id"], t]

    solver = pulp.HiGHS(msg=False, timeLimit=30) if "HiGHS" in pulp.listSolvers(onlyAvailable=True) \
        else pulp.PULP_CBC_CMD(msg=False, timeLimit=30)
    prob.solve(solver)
    if pulp.LpStatus[prob.status] not in ("Optimal", "Not Solved") or prob.objective.value() is None:
        return None

    by_id = {p["id"]: p for p in pool}
    chosen = [i for i in x if x[i].value() > 0.5]
    out_ids = sorted(squad_ids - set(chosen), key=lambda i: -by_id[i]["now_cost"] if i in by_id else 0)
    in_ids = sorted(set(chosen) - squad_ids, key=lambda i: -by_id[i]["now_cost"])
    xi0 = [i for i in chosen if s[i, T[0]].value() > 0.5]
    cap = [[i for i in chosen if c[i, t].value() > 0.5][0] for t in T]
    spent = sum(cost(by_id[i]) for i in chosen)
    budget = bank + sum(sell_prices.get(i, 0) for i in squad_ids)
    return {
        "objective": round(prob.objective.value(), 2),
        "hits": int(round(hits.value() or 0)),
        "out": out_ids, "in": in_ids, "squad": chosen,
        "xi_next": xi0, "bench_next": [i for i in chosen if i not in xi0],
        "captains": cap,
        "bank_after": budget - spent,
    }
