"""Where countries are, so the model can learn how much being close to the venue helps (crowds, travel, climate)."""
import io
import math

import pandas as pd

from fpl import data as fdata

CSV = "https://raw.githubusercontent.com/google/dspl/master/samples/google/canonical/countries.csv"
NAME = {"Republic of Ireland": "Ireland", "Ivory Coast": "Côte d'Ivoire", "DR Congo": "Congo [DRC]", "Congo": "Congo [Republic]",
        "North Macedonia": "Macedonia [FYROM]", "Myanmar": "Myanmar [Burma]", "Palestine": "Palestinian Territories",
        "Eswatini": "Swaziland", "Tahiti": "French Polynesia", "United States Virgin Islands": "U.S. Virgin Islands",
        "Czech Republic": "Czech Republic", "China PR": "China", "Cape Verde": "Cape Verde", "São Tomé and Príncipe": "São Tomé and Príncipe"}
FIXED = {"England": (52.36, -1.17), "Scotland": (56.49, -4.20), "Wales": (52.13, -3.78), "Northern Ireland": (54.60, -6.70),
         "South Sudan": (7.86, 29.69), "Curaçao": (12.17, -68.98), "Bonaire": (12.20, -68.26), "Sint Maarten": (18.04, -63.05),
         "Saint Martin": (18.07, -63.08), "Zanzibar": (-6.16, 39.20), "Kosovo": (42.60, 20.90), "Gibraltar": (36.14, -5.35)}
_c = {}


def coords():
    if not _c:
        df = pd.read_csv(io.StringIO(fdata._get_text(CSV, "intl/countries", 365 * 24 * fdata.HOUR)))
        _c.update({r.name: (r.latitude, r.longitude) for r in df.itertuples() if pd.notna(r.latitude)})
    return _c


def where(country):
    if not country:
        return None
    if country in FIXED:
        return FIXED[country]
    c = coords()
    return c.get(NAME.get(country, country)) or c.get(country)


def km(a, b):
    pa, pb = where(a), where(b)
    if not pa or not pb:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (*pa, *pb))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def proximity(team, venue, scale):
    """1 for the venue country itself, fading with distance (exp(-km/scale)); 0 if unknown."""
    if not team or not venue:
        return 0.0
    if team == venue:
        return 1.0
    d = km(team, venue)
    return math.exp(-d / scale) if d is not None else 0.0


ISO_FIXED = {"England": "gb-eng", "Scotland": "gb-sct", "Wales": "gb-wls", "Northern Ireland": "gb-nir", "Kosovo": "xk",
             "Curaçao": "cw", "Bonaire": "bq", "Sint Maarten": "sx", "Saint Martin": "mf", "South Sudan": "ss", "Tahiti": "pf",
             "Republic of Ireland": "ie", "Ireland": "ie", "DR Congo": "cd", "Congo": "cg", "Ivory Coast": "ci",
             "North Macedonia": "mk", "Palestine": "ps", "Eswatini": "sz", "China PR": "cn", "Czech Republic": "cz", "Czechia": "cz",
             "United States": "us", "USA": "us", "South Korea": "kr", "North Korea": "kp", "Cape Verde": "cv",
             "United States Virgin Islands": "vi", "Kyrgyzstan": "kg", "Turkey": "tr", "Türkiye": "tr", "Iran": "ir",
             "Myanmar": "mm", "Gibraltar": "gi", "Zanzibar": "tz", "Hong Kong": "hk", "Macau": "mo", "Taiwan": "tw",
             "Brunei": "bn", "East Timor": "tl", "Timor-Leste": "tl", "Gambia": "gm", "Guinea-Bissau": "gw",
             "São Tomé and Príncipe": "st", "Bosnia and Herzegovina": "ba", "Vietnam": "vn", "Laos": "la", "Syria": "sy",
             "Russia": "ru", "Moldova": "md", "Bolivia": "bo", "Venezuela": "ve", "Tanzania": "tz", "UAE": "ae",
             "United Arab Emirates": "ae", "Saint Kitts and Nevis": "kn", "Saint Lucia": "lc", "Saint Vincent and the Grenadines": "vc"}
_iso = {}


def iso2(country):
    if not country:
        return None
    if country in ISO_FIXED:
        return ISO_FIXED[country]
    if not _iso:
        df = pd.read_csv(io.StringIO(fdata._get_text(CSV, "intl/countries", 365 * 24 * fdata.HOUR)))
        _iso.update({r.name: str(r.country).lower() for r in df.itertuples() if isinstance(r.country, str)})
    return _iso.get(NAME.get(country, country)) or _iso.get(country)


def flag(country, width=40):
    """Flag image URL (flagcdn) for a country / national team; None if unknown."""
    base = (country or "").replace(" Women", "")
    code = iso2(base)
    return f"https://flagcdn.com/w{width}/{code}.png" if code else None
