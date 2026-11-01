"""Price-change predictions from FPL's own price-progress fields.

price_change_percent: progress towards the next change, -100 (fall) .. +100 (rise).
price_change_projections: FPL's projected progress at the next few price updates (offset 0 = next update,
usually overnight), each with a likelihood from -5 (fall certain) to +5 (rise certain).
"""

ETA_LABEL = {0: "Tonight", 1: "Tomorrow", 2: "In 2 days"}


def predict(e):
    pct = float(e.get("price_change_percent") or 0)
    proj = e.get("price_change_projections") or []
    direction, eta = None, None
    for p in proj:
        v, lk = float(p.get("projected_percent") or 0), int(p.get("likelihood") or 0)
        if v >= 100 or lk >= 5:
            direction, eta = "rise", p["offset"]
            break
        if v <= -100 or lk <= -5:
            direction, eta = "fall", p["offset"]
            break
    lk0 = int(proj[0]["likelihood"]) if proj else 0
    if direction is None and abs(lk0) >= 4:
        direction = "rise" if lk0 > 0 else "fall"
    if direction and eta is not None:
        label = f"{'Rise' if direction == 'rise' else 'Fall'} {ETA_LABEL.get(eta, f'in {eta} days').lower()}"
    elif direction:
        label = f"{'Rise' if direction == 'rise' else 'Fall'} likely soon"
    elif abs(pct) >= 60:
        label = "Building towards a " + ("rise" if pct > 0 else "fall")
    else:
        label = "Stable"
    return {
        "pct": round(pct, 1), "rate": e.get("price_change_hourly_rate"),
        "projections": [{"offset": p["offset"], "pct": float(p["projected_percent"]), "likelihood": p["likelihood"]} for p in proj],
        "direction": direction, "eta": eta, "label": label,
        "net_transfers_gw": e.get("transfers_in_event", 0) - e.get("transfers_out_event", 0),
        "changed_this_gw": e.get("cost_change_event", 0), "change_since_start": e.get("cost_change_start", 0),
        "locked_until": e.get("price_change_locked_until"), "calibrating": e.get("price_change_calibrating"),
    }
