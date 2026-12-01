"""Loading and querying KKM open data.

Every dataset is a CSV published by the Ministry of Health Malaysia (KKM) on GitHub.
Files are downloaded on first use and kept in memory for a few hours.
The query functions take plain lists of rows, so they can be tested without a network.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import threading
import time
import urllib.request
from collections import OrderedDict
from datetime import date, timedelta

RAW = "https://raw.githubusercontent.com/MoH-Malaysia/{repo}/main/{path}"

SOURCES = {
    "donations_state": ("data-darah-public", "donations_state.csv"),
    "donations_facility": ("data-darah-public", "donations_facility.csv"),
    "newdonors_state": ("data-darah-public", "newdonors_state.csv"),
    "newdonors_facility": ("data-darah-public", "newdonors_facility.csv"),
    "pledges_state": ("data-organ-public", "pledges_state.csv"),
    "facilities": ("data-resources-public", "facilities_master.csv"),
    "bedutil_state": ("data-resources-public", "bedutil_state.csv"),
    "bedutil_facility": ("data-resources-public", "bedutil_facility.csv"),
}
METADATA = ("kkmnow-data", "metadata_updated_date.json")

CACHE_SECONDS = 6 * 3600
USER_AGENT = "kkm-data-mcp (+https://github.com/azuriru3/kkm-data-mcp)"

AGE_BANDS = ["17-24", "25-29", "30-34", "35-39", "40-44", "45-49", "50-54", "55-59", "60-64", "other"]
BLOOD_FIELDS = [
    "daily", "blood_a", "blood_b", "blood_o", "blood_ab",
    "location_centre", "location_mobile",
    "type_wholeblood", "type_apheresis_platelet", "type_apheresis_plasma", "type_other",
    "social_civilian", "social_student", "social_policearmy",
    "donations_new", "donations_regular", "donations_irregular",
]
MAX_ROWS = 400


class DataError(ValueError):
    """A problem with the request that the caller can fix (bad name, bad date)."""


# ---------------------------------------------------------------- fetching

_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def _download(repo: str, path: str) -> str:
    req = urllib.request.Request(RAW.format(repo=repo, path=path), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8-sig")


def _cached(key: str, loader):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    value = loader()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def rows(name: str) -> list[dict]:
    """All rows of a dataset as dicts of strings."""
    repo, path = SOURCES[name]
    return _cached(name, lambda: list(csv.DictReader(io.StringIO(_download(repo, path)))))


def kkmnow_metadata() -> dict:
    return _cached("metadata", lambda: json.loads(_download(*METADATA)))


# ---------------------------------------------------------------- names

def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def norm_state(name: str) -> str:
    """Comparable form of a state name: 'W.P. Kuala Lumpur', 'Wp Kuala Lumpur' and
    'WILAYAH PERSEKUTUAN KUALA LUMPUR' all become 'wp kuala lumpur'."""
    s = clean(name).lower().replace(".", " ")
    s = re.sub(r"\bwilayah persekutuan\b", "wp", s)
    s = re.sub(r"\bw p\b", "wp", s)
    s = re.sub(r"\b(penang)\b", "pulau pinang", s)
    s = re.sub(r"\b(n sembilan|negri sembilan)\b", "negeri sembilan", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in {"kuala lumpur", "kl"}:
        s = "wp kuala lumpur"
    elif s in {"putrajaya", "labuan"}:
        s = "wp " + s
    elif s in {"msia", "my", "national", "all"}:
        s = "malaysia"
    return s


def display_name(raw_names: set[str]) -> str:
    """One readable name for a state that the source spells several ways."""
    dotted = sorted(n for n in raw_names if "W.P." in n)
    return dotted[0] if dotted else sorted(raw_names)[0]


def pick_state(name: str, raw_names) -> str:
    """Return the normalised state, or raise DataError listing the states that exist."""
    groups: dict[str, set[str]] = {}
    for n in raw_names:
        groups.setdefault(norm_state(n), set()).add(n)
    s = norm_state(name)
    if s not in groups:
        shown = sorted(display_name(v) for v in groups.values())
        raise DataError(f"Unknown state '{name}'. Available: {', '.join(shown)}.")
    return s


def pick_name(query: str, names: list[str], what: str) -> str:
    """Match a hospital name: exact (case-insensitive) first, then a unique substring."""
    q = clean(query).lower()
    exact = [n for n in names if n.lower() == q]
    if exact:
        return exact[0]
    hits = [n for n in names if q in n.lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise DataError(f"No {what} matches '{query}'. Available: {', '.join(names)}.")
    raise DataError(f"'{query}' matches several {what}s: {', '.join(hits)}. Be more specific.")


# ---------------------------------------------------------------- dates

def parse_date(value: str | None, field: str) -> date | None:
    if not value:
        return None
    v = value.strip()
    try:
        if re.fullmatch(r"\d{4}", v):
            return date(int(v), 1, 1)
        if re.fullmatch(r"\d{4}-\d{2}", v):
            y, m = map(int, v.split("-"))
            return date(y, m, 1)
        return date.fromisoformat(v)
    except ValueError:
        raise DataError(f"{field} must be YYYY, YYYY-MM or YYYY-MM-DD, got '{value}'.") from None


def end_of(value: str | None, field: str) -> date | None:
    """Like parse_date, but '2025' means 31 Dec 2025 and '2025-02' means 28 Feb 2025."""
    d = parse_date(value, field)
    if d is None:
        return None
    v = value.strip()
    if re.fullmatch(r"\d{4}", v):
        return date(d.year, 12, 31)
    if re.fullmatch(r"\d{4}-\d{2}", v):
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        return nxt - timedelta(days=1)
    return d


def period_key(d: str, period: str) -> str:
    return {"day": d, "month": d[:7], "year": d[:4]}[period]


def default_start(latest: date, period: str) -> date:
    if period == "day":
        return latest - timedelta(days=29)
    if period == "month":
        y, m = latest.year, latest.month - 11
        while m < 1:
            m += 12
            y -= 1
        return date(y, m, 1)
    return date(1900, 1, 1)


def window(all_dates: list[str], start: str | None, end: str | None, period: str) -> tuple[date, date]:
    if period not in ("day", "month", "year"):
        raise DataError("period must be 'day', 'month' or 'year'.")
    latest = date.fromisoformat(max(all_dates))
    lo = parse_date(start, "start") or default_start(latest, period)
    hi = end_of(end, "end") or latest
    if lo > hi:
        raise DataError(f"start ({lo}) is after end ({hi}).")
    return lo, hi


# ---------------------------------------------------------------- aggregation

def aggregate(data: list[dict], fields: list[str], lo: date, hi: date, period: str) -> list[dict]:
    """Sum integer fields per period for rows already filtered to one place."""
    a, b = lo.isoformat(), hi.isoformat()
    out: OrderedDict[str, dict] = OrderedDict()
    days: dict[str, set] = {}
    for r in sorted(data, key=lambda r: r["date"]):
        d = r["date"]
        if d < a or d > b:
            continue
        k = period_key(d, period)
        acc = out.setdefault(k, {f: 0 for f in fields})
        for f in fields:
            acc[f] += int(float(r.get(f) or 0))
        days.setdefault(k, set()).add(d)
    result = []
    for k, acc in out.items():
        row = {"period": k, "days": len(days[k])}
        row.update(acc)
        result.append(row)
    if len(result) > MAX_ROWS:
        raise DataError(
            f"That would return {len(result)} rows. Use a shorter date range or a coarser period."
        )
    return result


def totals(table: list[dict], fields: list[str]) -> dict:
    return {f: sum(r[f] for r in table) for f in fields}


# ---------------------------------------------------------------- blood

def blood_donations(state_rows, facility_rows, state=None, hospital=None, start=None, end=None, period="month"):
    if hospital:
        names = sorted({r["hospital"] for r in facility_rows if r["hospital"]})
        place = pick_name(hospital, names, "blood bank hospital")
        data = [r for r in facility_rows if r["hospital"] == place]
    else:
        s = pick_state(state or "Malaysia", {r["state"] for r in state_rows})
        data = [r for r in state_rows if norm_state(r["state"]) == s]
        place = next(r["state"] for r in data)
    lo, hi = window([r["date"] for r in data], start, end, period)
    table = aggregate(data, BLOOD_FIELDS, lo, hi, period)
    tot = _rename(totals(table, BLOOD_FIELDS))
    return {
        "place": place,
        "from": lo.isoformat(),
        "to": hi.isoformat(),
        "latest_data": max(r["date"] for r in data),
        "period": period,
        "fields": {
            "donations": "total donations",
            "blood_*": "donations by ABO blood group",
            "location_*": "at a blood bank centre or a mobile drive",
            "type_*": "whole blood or apheresis (platelet, plasma)",
            "social_*": "donor group",
            "donations_*": "first-time, regular or irregular donors",
        },
        "total": tot,
        "rows": [_rename(r) for r in table],
    }


def _rename(r: dict) -> dict:
    r = dict(r)
    r["donations"] = r.pop("daily")
    return r


def new_donors_by_age(state_rows, facility_rows, state=None, hospital=None, start=None, end=None):
    if hospital:
        names = sorted({r["hospital"] for r in facility_rows if r["hospital"]})
        place = pick_name(hospital, names, "blood bank hospital")
        data = [r for r in facility_rows if r["hospital"] == place]
    else:
        s = pick_state(state or "Malaysia", {r["state"] for r in state_rows})
        data = [r for r in state_rows if norm_state(r["state"]) == s]
        place = next(r["state"] for r in data)
    lo, hi = window([r["date"] for r in data], start, end, "month")
    table = aggregate(data, AGE_BANDS + ["total"], lo, hi, "year")
    tot = totals(table, AGE_BANDS + ["total"])
    share = {b: round(100 * tot[b] / tot["total"], 1) if tot["total"] else 0 for b in AGE_BANDS}
    return {
        "place": place,
        "from": lo.isoformat(),
        "to": hi.isoformat(),
        "latest_data": max(r["date"] for r in data),
        "new_donors": tot["total"],
        "by_age": {b: tot[b] for b in AGE_BANDS},
        "percent_by_age": share,
    }


# ---------------------------------------------------------------- organ pledges

def organ_pledges(pledge_rows, state=None, start=None, end=None, period="year"):
    s = pick_state(state or "Malaysia", {r["state"] for r in pledge_rows})
    data = [r for r in pledge_rows if norm_state(r["state"]) == s]
    lo, hi = window([r["date"] for r in data], start, end, period)
    table = aggregate(data, ["daily"], lo, hi, period)
    for r in table:
        r["pledges"] = r.pop("daily")
    return {
        "place": display_name({r["state"] for r in data}),
        "from": lo.isoformat(),
        "to": hi.isoformat(),
        "latest_data": max(r["date"] for r in data),
        "period": period,
        "total_pledges": sum(r["pledges"] for r in table),
        "rows": table,
    }


# ---------------------------------------------------------------- facilities

def facility_record(r: dict, distance_km: float | None = None) -> dict:
    out = {
        "code": clean(r["KOD_FASILITI"]),
        "name": clean(r["NAMA"]),
        "category": clean(r["KATEGORI_FASILITI"]),
        "type": clean(r["JENIS_FASILITI"]),
        "agency": clean(r["SUBSEKTOR"]),
        "state": clean(r["NEGERI"]),
        "district": clean(r["DAERAH"]),
        "address": clean(r["ALAMAT"]),
        "town": clean(r["BANDAR"]),
        "postcode": clean(r["POSKOD"]),
        "phone": clean(r["TELEFON"]),
        "email": clean(r["EMEL"]),
        "latitude": _num(r["LATITUD"]),
        "longitude": _num(r["LONGITUD"]),
    }
    if distance_km is not None:
        out["distance_km"] = round(distance_km, 2)
    return {k: v for k, v in out.items() if v not in ("", None)}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


CATEGORY_ALIASES = {
    "clinic": "KLINIK",
    "klinik": "KLINIK",
    "dental": "KLINIK PERGIGIAN",
    "dental clinic": "KLINIK PERGIGIAN",
    "hospital": "HOSPITAL",
    "health office": "PEJABAT KESIHATAN",
    "dental health office": "PEJABAT KESIHATAN PERGIGIAN",
    "lab": "MAKMAL",
    "laboratory": "MAKMAL",
    "pharmacy": "PEJABAT FARMASI",
    "state health department": "JABATAN KESIHATAN NEGERI",
    "health promotion centre": "PUSAT PROMOSI KESIHATAN",
    "institution": "INSTITUSI",
    "other": "LAIN-LAIN",
}


def facility_filter(fac_rows, state=None, district=None, category=None):
    data = fac_rows
    if state:
        s = norm_state(state)
        avail = {norm_state(r["NEGERI"]) for r in fac_rows}
        # KKM lists a few joint "KL dan Putrajaya" offices; include them for either.
        ok = {x for x in avail if x == s or (s in ("wp kuala lumpur", "wp putrajaya") and "dan putrajaya" in x)}
        if not ok:
            shown = sorted({clean(r["NEGERI"]).title() for r in fac_rows})
            raise DataError(f"Unknown state '{state}'. Available: {', '.join(shown)}.")
        data = [r for r in data if norm_state(r["NEGERI"]) in ok]
    if district:
        d = clean(district).lower()
        data = [r for r in data if d in clean(r["DAERAH"]).lower() or d in clean(r["DAERAH_PENTADBIRAN"]).lower()]
    if category:
        c = clean(category)
        cat = CATEGORY_ALIASES.get(c.lower(), c.upper())
        cats = {clean(r["KATEGORI_FASILITI"]) for r in fac_rows}
        if cat not in cats:
            raise DataError(f"Unknown category '{category}'. Available: {', '.join(sorted(cats))}.")
        data = [r for r in data if clean(r["KATEGORI_FASILITI"]) == cat]
    return data


def search_facilities(fac_rows, query=None, state=None, district=None, category=None, limit=20):
    data = facility_filter(fac_rows, state, district, category)
    if query:
        words = clean(query).lower().split()
        def hay(r):
            return " ".join(clean(r[k]).lower() for k in ("NAMA", "ALAMAT", "BANDAR", "POSKOD", "KOD_FASILITI", "JENIS_FASILITI"))
        phrase = " ".join(words)
        data = [r for r in data if all(w in hay(r) for w in words)]
        data.sort(key=lambda r: (phrase not in hay(r), phrase not in clean(r["NAMA"]).lower()))
    limit = max(1, min(int(limit), 100))
    return {"matches": len(data), "returned": min(len(data), limit), "facilities": [facility_record(r) for r in data[:limit]]}


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def nearest_facilities(fac_rows, latitude, longitude, category=None, limit=5):
    if not (0 <= latitude <= 8 and 98 <= longitude <= 120):
        raise DataError("That point is outside Malaysia. Give latitude and longitude in decimal degrees, for example 3.139, 101.687.")
    data = facility_filter(fac_rows, category=category)
    scored = []
    for r in data:
        la, lo = _num(r["LATITUD"]), _num(r["LONGITUD"])
        if la is None or lo is None:
            continue
        scored.append((haversine_km(latitude, longitude, la, lo), r))
    scored.sort(key=lambda t: t[0])
    limit = max(1, min(int(limit), 50))
    return {
        "from": {"latitude": latitude, "longitude": longitude},
        "note": "Straight-line distance, not travel distance.",
        "facilities": [facility_record(r, d) for d, r in scored[:limit]],
    }


def get_facility(fac_rows, code):
    c = clean(code).upper()
    for r in fac_rows:
        if clean(r["KOD_FASILITI"]).upper() == c:
            return facility_record(r)
    raise DataError(f"No facility with code '{code}'.")


def facility_summary(fac_rows, state=None):
    data = facility_filter(fac_rows, state=state)
    by_cat: dict[str, int] = {}
    by_state: dict[str, int] = {}
    for r in data:
        by_cat[clean(r["KATEGORI_FASILITI"])] = by_cat.get(clean(r["KATEGORI_FASILITI"]), 0) + 1
        by_state[clean(r["NEGERI"])] = by_state.get(clean(r["NEGERI"]), 0) + 1
    return {
        "total": len(data),
        "by_category": dict(sorted(by_cat.items(), key=lambda t: -t[1])),
        "by_state": dict(sorted(by_state.items(), key=lambda t: -t[1])),
        "note": "Public facilities registered with KKM as at 31 December 2025 (KKM, KPT and armed forces). Private clinics and hospitals are not included.",
    }


# ---------------------------------------------------------------- beds

def bed_utilisation(state_rows, facility_rows, state=None, hospital=None, as_of=None):
    def fmt(r, key):
        out = {key: r[key]}
        if "state" in r and key != "state":
            out["state"] = r["state"]
        for f, label in [("beds_nonicu", "non_icu_beds"), ("util_nonicu", "non_icu_utilisation_pct"),
                         ("beds_icu", "icu_beds"), ("util_icu", "icu_utilisation_pct"),
                         ("vent", "ventilators"), ("util_vent", "ventilator_utilisation_pct")]:
            v = _num(r.get(f))
            if v is not None:
                out[label] = round(v, 1) if "pct" in label else int(v)
        return out

    if hospital:
        names = sorted({r["hospital"] for r in facility_rows if r["hospital"]})
        name = pick_name(hospital, names, "hospital")
        rows_ = [fmt(r, "hospital") for r in facility_rows if r["hospital"] == name]
    elif state:
        s = pick_state(state, {r["state"] for r in state_rows})
        rows_ = [fmt(r, "state") for r in state_rows if norm_state(r["state"]) == s]
        rows_ += [fmt(r, "hospital") for r in facility_rows if norm_state(r["state"]) == s and _num(r.get("beds_nonicu")) is not None]
    else:
        rows_ = [fmt(r, "state") for r in state_rows]
    return {
        "as_of": as_of or "unknown",
        "note": "A snapshot, not live occupancy. Utilisation is the percentage of beds, ICU beds or ventilators in use. Hospitals that did not report are left out.",
        "rows": rows_,
    }
