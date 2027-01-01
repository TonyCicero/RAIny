"""
Score published RAIny forecasts (site/archive) against what happened, next to what the National Weather Service,
each model and the plain blend said at the same moment (data/guidance, saved by forecast.py).
Writes site/verify.json and site/storms.json for site/accuracy.html.
"""
import csv, io, json, datetime as dt
from pathlib import Path
import netCDF4
import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "site" / "archive"
GUIDANCE = ROOT / "data" / "guidance"
STORMS = ROOT / "site" / "storms.json"
US, BLEND = "RAIny (published)", "blend"
# Forecasts made in different ways are never scored together. Keep in step with METHOD in forecast.py.
METHODS = {1: "Original blend", 2: "Grok forecaster"}
# Forecasts from before guidance was saved use model runs downloaded back then. The folder empties itself as they age.
RUNS = ROOT / "data" / "runs"
LAST_DOWNLOAD = dt.datetime(2027, 1, 1, 19, 4, tzinfo=dt.timezone.utc)
MODELS = ["gfs_seamless", "ecmwf_ifs025", "gem_seamless", "icon_seamless"]
# airport: (lat, lon, name of the nearest city in the published forecast)
STATIONS = {"DCA": (38.85, -77.03, "Washington"), "BWI": (39.17, -76.68, "Baltimore"),
    "PHL": (39.87, -75.23, "Philadelphia"), "ACY": (39.45, -74.57, "Atlantic City"),
    "RIC": (37.51, -77.32, "Richmond"), "ORF": (36.90, -76.19, "Norfolk"), "ROA": (37.32, -79.97, "Roanoke"),
    "PIT": (40.49, -80.23, "Pittsburgh"), "MDT": (40.19, -76.76, "Harrisburg"),
    "AVP": (41.34, -75.72, "Scranton"), "ERI": (42.08, -80.18, "Erie")}
DAYS = 30
LEADS = [("0-24 h", 0, 24), ("24-48 h", 24, 48), ("48-72 h", 48, 72), ("3-7 days", 72, 168)]
MIN_DAYS = 10  # with fewer days of weather, we do not claim a difference
HOUR = dt.timedelta(hours=1)
parse = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=dt.timezone.utc)

def download(stations, start, end):
    """Airport reports from the Iowa Environmental Mesonet, as CSV text."""
    r = requests.get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", timeout=180, params={
        "station": stations, "data": ["tmpf", "gust", "p01i", "wxcodes"], "report_type": ["3", "4"],
        "sts": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "ets": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tz": "UTC", "format": "onlycomma", "missing": "M", "trace": "T"})
    r.raise_for_status()
    return r.text

def observations(text):
    """{(station, hour): {temp, gust, rain, wx}}. Hourly rain resets near :52, so shift by 7 minutes."""
    out = {}
    num = lambda v: None if v in ("M", "") else .001 if v == "T" else float(v)
    for row in sorted(csv.DictReader(io.StringIO(text)), key=lambda r: r["valid"]):
        t = parse(row["valid"].replace(" ", "T")) + dt.timedelta(minutes=7)
        hour = t.replace(minute=0, second=0, microsecond=0) + HOUR
        o = out.setdefault((row["station"], hour), {"temp": None, "gust": None, "rain": None, "wx": ""})
        temp, gust, rain = num(row["tmpf"]), num(row["gust"]), num(row["p01i"])
        o["temp"] = temp if temp is not None else o["temp"]
        if gust is not None:
            o["gust"] = max(o["gust"] or 0, gust * 1.15078)  # knots to mph
        if rain is not None:
            o["rain"] = max(o["rain"] or 0, rain)
        o["wx"] += " " + ("" if row["wxcodes"] == "M" else row["wxcodes"])
    return out

def observed_type(wx):
    if any(c in wx for c in ("FZRA", "FZDZ", "PL")):
        return "ice"
    if "SN" in wx or "SG" in wx:
        return "snow"
    return "rain" if "RA" in wx or "DZ" in wx else None

def rows_from_frames(frames):
    """Running-total frames (ours or the blend) as one row per period."""
    last, rows = {"snow": 0, "ice": 0, "rain": 0}, []
    for f in frames:
        d = {k: max(0, f[k] - last[k]) for k in last}
        last = f
        ratio = min(14, max(7, 7 - ((f["temp"] - 32) * 5 / 9 - .5) * .82))  # snow back to water
        kind = "ice" if d["ice"] >= .005 else "snow" if d["snow"] >= .05 and d["snow"] / 10 >= d["rain"] \
            else "rain" if d["rain"] >= .005 else None
        rows.append({"temp": f["temp"], "gust": f["gust"], "precip": d["rain"] + d["ice"] + d["snow"] / ratio,
                     "snow": d["snow"], "kind": kind})
    return rows

def saved_guidance(stamp):
    """What every other source said when we published: ({source: {city: rows}}, {source: {city: hourly snow}})."""
    path = GUIDANCE / f"{stamp}.json"
    if not path.exists():
        return {}, {}
    saved = json.loads(path.read_text())
    out = {source: {city: [dict(zip(("temp", "gust", "precip"), row)) for row in rows]
                    for city, rows in cities.items()} for source, cities in saved["sources"].items()}
    out[BLEND] = {city: rows_from_frames(frames) for city, frames in saved["blend"].items()}
    return out, saved["hourly_snow"]

def old_runs(issued, start, count, step):
    """The model runs behind forecasts made before guidance was saved, in the same form."""
    out, snow = {}, {}
    if issued > LAST_DOWNLOAD:  # its runs were never downloaded, and an older run would make the model look worse
        return out, snow
    ready = issued - 7 * HOUR
    newest = ready.replace(hour=ready.hour // 6 * 6, minute=0, second=0, microsecond=0)
    for model in MODELS:
        for back in (0, 6, 12):
            path = RUNS / f"{model}_{newest - back * HOUR:%Y-%m-%dT%H}.json"
            if path.exists():
                run = {place.removeprefix("city:"): h for place, h in json.loads(path.read_text()).items()}
                out[model] = {place: run_rows(h, start, count, step) for place, h in run.items()}
                snow[model] = {place: run_snow(h, start, count * step) for place, h in run.items()}
                break
    return out, snow

def run_snow(h, start, hours):
    """Inches of snow in each hour from the start. An amount stamped 13:00 fell between 12:00 and 13:00."""
    fell = {parse(t): v for t, v in zip(h["time"], h.get("snowfall", []))}
    values = [fell.get(start + HOUR * (i + 1)) for i in range(hours)]
    return [None if v is None else v / 2.54 for v in values]

def run_rows(h, start, count, step):
    """Put one place of a downloaded model run on the same periods as our forecast."""
    index, rows = {parse(t): i for i, t in enumerate(h["time"])}, []
    for n in range(count):
        ids = [index.get(start + HOUR * (n * step + k)) for k in range(step)]
        cols = []
        for name in ("temperature_2m", "wind_gusts_10m", "precipitation"):
            values = [None if i is None else h[name][i] for i in ids]
            cols.append(None if None in values else values)
        t, g, p = cols
        rows.append({"temp": None if t is None else sum(t) / step * 9 / 5 + 32, "gust": None if g is None else max(g),
                     "precip": None if p is None else sum(p) / 25.4})
    return rows

SNOW = ROOT / "data" / "snow"
TO_INCHES = {"m": 39.3701, "meters": 39.3701, "mm": 1 / 25.4, "cm": 1 / 2.54, "in": 1, "inches": 1}

ANALYSES = {}  # each analysis is downloaded at most once per run

def snow_observed(end, points, now):
    if end not in ANALYSES:
        ANALYSES[end] = download_snow(end, points, now)
    return ANALYSES[end]

def download_snow(end, points, now):
    """
    {point: inches} for the 24 h ending at `end`, from the NOHRSC National Snowfall Analysis. None if unavailable.
    """
    path = SNOW / f"{end:%Y%m%d%H}.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if set(points) <= set(saved):
            return saved
    url = f"https://www.nohrsc.noaa.gov/snowfall_v2/data/{end:%Y%m}/sfav2_CONUS_24h_{end:%Y%m%d%H}.nc"
    try:
        r = requests.get(url, timeout=180)
        r.raise_for_status()
        with netCDF4.Dataset("snow", memory=r.content) as nc:
            lat, lon = np.array(nc["lat"][:]), np.array(nc["lon"][:])
            grid = nc["Data"]  # by name: lat_bounds and lon_bounds are also 2-D
            factor = TO_INCHES[grid.units.strip().lower()]
            values = np.ma.masked_less(np.ma.masked_invalid(grid[:]), 0)
            if values.count() and values.max() * factor > 100:  # impossible in 24 h: wrong unit
                raise ValueError(f"implausible snowfall, check units: max {values.max()} {grid.units}")
    except Exception as e:
        print("snow analysis unavailable", end, repr(e))
        return None
    out = {}
    for name, (la, lo) in points.items():
        v = values[np.abs(lat - la).argmin(), np.abs(lon - lo).argmin()]
        out[name] = None if np.ma.is_masked(v) else round(float(v) * factor, 2)
    if now - end > 48 * HOUR:  # later reports can still revise a recent analysis
        SNOW.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, separators=(",", ":")))
    return out

def between(rows, var, start, step, a, b):
    """Forecast amount (or peak, for gusts) from time a to b. None if the forecast does not cover it all."""
    lo, hi = (a - start) / HOUR / step, (b - start) / HOUR / step
    if lo < 0 or hi > len(rows):
        return None
    parts = [(rows[i].get(var), min(hi, i + 1) - max(lo, i)) for i in range(int(lo), int(np.ceil(hi)))]
    if any(v is None for v, _ in parts):
        return None
    return max(v for v, _ in parts) if var == "gust" else sum(v * share for v, share in parts)

def snow_said(fc, source, city, a, b):
    """A source's snow at a city from time a to b: exact hours for other sources, 3 h periods for ours and the blend."""
    if source in fc["hourly_snow"]:
        rows = [{"snow": v} for v in fc["hourly_snow"][source][city]]
        return between(rows, "snow", fc["start"], 1, a, b)
    return between(fc["cities"][source][city], "snow", fc["start"], fc["data"]["step"], a, b)

def places(forecasts):
    """Every point we read from the snow analysis."""
    data = forecasts[-1]["data"]
    return {**{f"city:{c['name']}": (c["lat"], c["lon"]) for c in data["cities"]},
            **{f"grid:{la},{lo}": (la, lo) for la in data["lats"] for lo in data["lons"]}}

def scored_days(forecasts, now):
    """The ends of all 24 h periods (ending 12 UTC) that are over and that some forecast covers from the start."""
    if not forecasts:
        return
    end = min(f["start"] for f in forecasts).replace(hour=12) + 24 * HOUR
    while end <= now - 12 * HOUR:
        yield end
        end += 24 * HOUR

def daily(forecasts, obs, now):
    """
    Score 24 h periods ending 12 UTC: snow for every source, and RAIny's differences for the map.
    """
    samples, maps = {}, {}
    for end in scored_days(forecasts, now):
        begin = end - 24 * HOUR
        seen = snow_observed(end, places(forecasts), now)
        for fc in forecasts:
            ahead = (begin - fc["issued"]) / HOUR
            lead = next((name for name, a, b in LEADS if a <= ahead < b), None)
            if lead is None:
                continue
            entry = {"end": end.isoformat(), "lead": lead, "run": fc["issued"].isoformat(), "method": fc["method"],
                     "snow": None, "temp": [], "gust": [], "precip": []}
            d = fc["data"]
            if seen:
                for c in d["cities"]:
                    key = f"city:{c['name']}"
                    values = {source: snow_said(fc, source, c["name"], begin, end) for source in fc["cities"]}
                    truth = seen.get(key)
                    # skip snowless cases, which would make every source look perfect
                    if truth is None or max([truth] + [v for v in values.values() if v is not None]) < .1:
                        continue
                    for source, v in values.items():
                        if v is not None and len(values) > 1:
                            samples.setdefault(("snow", lead), {}).setdefault(source, {})[
                                (fc["stamp"], key, f"{end:%Y-%m-%d}")] = (v, truth)
                rows = []
                for j, la in enumerate(d["lats"]):
                    for i, lo in enumerate(d["lons"]):
                        v = between(fc["grid"][j * len(d["lons"]) + i], "snow", fc["start"], d["step"], begin, end)
                        truth = seen.get(f"grid:{la},{lo}")
                        if v is not None and truth is not None and max(v, truth) >= .1:
                            rows.append([la, lo, round(v, 1), round(truth, 1)])
                entry["snow"] = rows  # empty: verified, and no snow anywhere
            for station, frames in fc["sources"][US].items():
                pairs = []
                for n, frame in enumerate(frames):
                    hours = [fc["start"] + HOUR * (n * d["step"] + k) for k in range(d["step"])]
                    found = [obs.get((station, h)) for h in hours]
                    if hours[0] >= begin and hours[-1] < end and None not in found:
                        pairs.append((frame, found))
                if len(pairs) < 24 // d["step"] - 1:
                    continue
                hourly = [o for _, found in pairs for o in found]
                la, lo = STATIONS[station][:2]
                temps = [o["temp"] for o in hourly]
                if None not in temps:
                    entry["temp"].append([la, lo, round(sum(f["temp"] for f, _ in pairs) / len(pairs), 1),
                                          round(sum(temps) / len(temps), 1)])
                gusts = [o["gust"] for o in hourly if o["gust"] is not None]
                if gusts:
                    entry["gust"].append([la, lo, max(f["gust"] for f, _ in pairs), round(max(gusts))])
                rains = [o["rain"] for o in hourly]
                if None not in rains:
                    entry["precip"].append([la, lo, round(sum(f["precip"] for f, _ in pairs), 2), round(sum(rains), 2)])
            if entry["snow"] is not None or entry["temp"] or entry["precip"]:
                maps[(entry["end"], fc["stamp"])] = entry
    return samples, list(maps.values())

def versus(ours, theirs, cases):
    """
    Our average miss minus theirs (negative: we were closer), with a 95% range. Whole days are resampled,
    because errors at nearby places and hours on the same day are not independent evidence.
    """
    days = {}
    for k in cases:
        (f, o), (g, _) = ours[k], theirs[k]
        d = days.setdefault(k[-1], [0, 0])
        d[0] += abs(f - o) - abs(g - o)
        d[1] += 1
    totals = np.array(list(days.values()), dtype=float)
    picks = np.random.default_rng(0).integers(0, len(totals), (2000, len(totals)))
    drawn = totals[picks].sum(axis=1)
    lo, hi = np.percentile(drawn[:, 0] / drawn[:, 1], [2.5, 97.5])
    verdict = "early" if len(totals) < MIN_DAYS else "better" if hi < 0 else "worse" if lo > 0 else "unclear"
    return {"diff": round(totals[:, 0].sum() / totals[:, 1].sum(), 3), "low": round(float(lo), 3),
            "high": round(float(hi), 3), "verdict": verdict}

def score(forecasts, obs, now, snow):
    """
    Scores for forecasts that share one method. Returns ({measure: {lead: {days, rows, left_out}}}, type accuracy).
    """
    stamps = {f["stamp"] for f in forecasts}
    samples, types = {}, {}
    for key, by_source in snow.items():
        mine = {s: {k: v for k, v in cases.items() if k[0] in stamps} for s, cases in by_source.items()}
        if any(mine.values()):
            samples[key] = {s: v for s, v in mine.items() if v}
    for fc in forecasts:
        if len(fc["sources"]) < 2:  # nothing to compare it with
            continue
        start, step, issued = fc["start"], fc["data"]["step"], fc["issued"]
        for source, stations in fc["sources"].items():
            for station, frames in stations.items():
                for n, frame in enumerate(frames):
                    hours = [start + HOUR * (n * step + i) for i in range(step)]
                    if hours[-1] > now - 2 * HOUR:
                        break
                    ahead = (hours[0] - issued) / HOUR
                    seen = [obs.get((station, h)) for h in hours]
                    if ahead < 0 or None in seen:  # never credit hours that had passed at publish time
                        continue
                    lead = next((name for name, a, b in LEADS if a <= ahead < b), None)
                    if lead is None:
                        continue
                    temps = [o["temp"] for o in seen]
                    gusts = [o["gust"] for o in seen if o["gust"] is not None]
                    rains = [o["rain"] for o in seen]
                    truth = {"temp": None if None in temps else sum(temps) / step,
                             "gust": max(gusts) if gusts else None,
                             "precip": None if None in rains else sum(rains)}
                    key = (fc["stamp"], station, n, f"{hours[0]:%Y-%m-%d}")
                    for var in truth:
                        if truth[var] is not None and frame[var] is not None:
                            samples.setdefault((var, lead), {}).setdefault(source, {})[key] = (frame[var], truth[var])
                    kind = observed_type(" ".join(o["wx"] for o in seen))
                    if kind and "kind" in frame:
                        t = types.setdefault(source, [0, 0])
                        t[0] += frame["kind"] == kind
                        t[1] += 1
    results = {}
    for (var, lead), by_source in samples.items():
        # compare like with like: only cases that every well-covered source forecast
        most = max(len(v) for v in by_source.values())
        fair = {s: v for s, v in by_source.items() if len(v) >= .8 * most}
        common = set.intersection(*(set(v) for v in fair.values()))
        if not common or US not in fair:
            continue
        rows = {}
        for source, values in fair.items():
            pairs = [values[k] for k in common]
            row = {"n": len(pairs), "mae": round(sum(abs(f - o) for f, o in pairs) / len(pairs), 3),
                   "bias": round(sum(f - o for f, o in pairs) / len(pairs), 3)}
            if var == "precip":  # did it call wet vs dry correctly?
                wet = [(f >= .01, o >= .01) for f, o in pairs]
                hits, events = sum(f and o for f, o in wet), sum(f or o for f, o in wet)
                row["csi"] = round(hits / events, 2) if events else None
            if source != US:
                row["vs"] = versus(fair[US], values, common)
            rows[source] = row
        everyone = set().union(*(f["sources"] for f in forecasts))
        results.setdefault(var, {})[lead] = {"days": len({k[-1] for k in common}), "rows": rows,
                                             "left_out": sorted(everyone - set(fair))}
    return results, {s: {"n": n, "pct": round(100 * c / n)} for s, (c, n) in types.items()}

def impactful(amounts):
    """Which measures make a day a storm, given {measure: {place: value}}."""
    count = lambda var, least: sum(v is not None and v >= least for v in amounts[var].values())
    return {var for var, hit in (("snow", count("snow", 3) or count("snow", 1) >= 3),
                                 ("gust", count("gust", 50) or count("gust", 45) >= 2),
                                 ("precip", count("precip", 1) >= 2)) if hit}

def observed_day(end, forecasts, obs, now):
    """What happened in the 24 h before `end`: snow at our cities, peak gust and precipitation at airports."""
    seen = snow_observed(end, places(forecasts), now) or {}
    out = {"snow": {k[5:]: v for k, v in seen.items() if k.startswith("city:")}, "gust": {}, "precip": {}}
    for station in STATIONS:
        hourly = [o for h in range(24) if (o := obs.get((station, end - 24 * HOUR + h * HOUR)))]
        gusts, rains = [o["gust"] for o in hourly if o["gust"] is not None], [o["rain"] for o in hourly]
        full = len(hourly) >= 22
        out["gust"][station] = max(gusts) if full and gusts else None
        out["precip"][station] = sum(rains) if len(hourly) == 24 and None not in rains else None
    return out

def combine(var, values):
    """A storm total (or peak gust) from daily values. None if a day is missing."""
    return None if None in values else max(values) if var == "gust" else sum(values)

def storm_cards(forecasts, obs, now):
    """
    A report card for every storm that happened or that we forecast, so our false alarms count too.
    Each shows the last forecast before the storm and the last one at least 36 h ahead.
    """
    def said(fc, source, var, a, b):
        if var == "snow":
            return {city: snow_said(fc, source, city, a, b) for city in fc["cities"][source]}
        return {station: between(rows, var, fc["start"], fc["data"]["step"], a, b)
                for station, rows in fc["sources"][source].items()}

    def latest(before, after):
        return next((f for f in reversed(forecasts) if after < f["issued"] <= before), None)

    storms = []
    for end in scored_days(forecasts, now):
        begin = end - 24 * HOUR
        last = latest(begin, begin - 48 * HOUR)
        if last is None:
            continue
        seen = observed_day(end, forecasts, obs, now)
        hit = impactful(seen)
        expected = impactful({v: said(last, US, v, begin, end) for v in seen})
        if not hit and not expected:
            continue
        if not storms or storms[-1]["end"] != begin:
            storms.append({"start": begin, "days": [], "vars": set(), "hit": set()})
        storms[-1]["end"] = end
        storms[-1]["days"].append(seen)
        storms[-1]["vars"] |= hit | expected
        storms[-1]["hit"] |= hit
    cards = []
    for storm in storms:
        a, b = storm["start"], storm["end"]
        runs = [f for f in (latest(a, a - 48 * HOUR), latest(a - 36 * HOUR, a - 96 * HOUR)) if f]
        runs = [f for i, f in enumerate(runs) if f not in runs[:i]]
        measures = {}
        for var in sorted(storm["vars"], key=["snow", "precip", "gust"].index):
            digits = {"snow": 1, "precip": 2, "gust": 0}[var]
            truth = {p: combine(var, [d[var].get(p) for d in storm["days"]]) for p in
                     (STATIONS if var != "snow" else [c["name"] for c in forecasts[-1]["data"]["cities"]])}
            tables = []
            for fc in runs:
                table = {s: said(fc, s, var, a, b) for s in fc["sources"]}
                rows = []
                for place, o in truth.items():
                    values = {s: v[place] for s, v in table.items() if v.get(place) is not None}
                    if o is None or US not in values or (var != "gust" and max([o, *values.values()]) < .1):
                        continue
                    rows.append([place if var == "snow" else STATIONS[place][2], round(o, digits),
                                 {s: round(v, digits) for s, v in values.items()}])
                if rows:  # a source missing some places is not ranked
                    miss = {s: round(sum(abs(r[2][s] - r[1]) for r in rows) / len(rows), 2)
                            for s in table if all(s in r[2] for r in rows)}
                    tables.append({"issued": fc["issued"].isoformat(), "method": fc["method"],
                                   "headline": fc["data"]["headline"], "miss": miss, "rows": rows})
            if tables:
                measures[var] = {"happened": var in storm["hit"], "forecasts": tables}
        if measures:
            cards.append({"start": a.isoformat(), "end": b.isoformat(), "measures": measures})
    return cards

def keep_storms(new, forecasts):
    """Add new cards to the ones already published, which stay for good after their forecasts leave the window."""
    old = json.loads(STORMS.read_text()) if STORMS.exists() else []
    first = min((f["issued"] for f in forecasts), default=None)
    kept = [c for c in old if first is None or parse(c["start"]) < first]  # no longer fully covered by our data
    new = [c for c in new if all(c["start"] >= k["end"] for k in kept)]
    return sorted(kept + new, key=lambda c: c["start"], reverse=True)

def main():
    now = dt.datetime.now(dt.timezone.utc)
    forecasts = []
    for path in sorted(ARCHIVE.glob("*.json")):
        data = json.loads(path.read_text())
        issued = parse(data["issued"][:16])
        if now - issued > dt.timedelta(days=DAYS):
            continue
        start, step = parse(data["start"][:16]), data["step"]
        ours = {c["name"]: rows_from_frames(c["f"]) for c in data["cities"]}
        others, hourly = saved_guidance(path.stem)
        if not others:
            others, hourly = old_runs(issued, start, max(map(len, ours.values())), step)
        cities = {US: ours, **{s: {c: table[c] for c in ours} for s, table in others.items()}}
        # airports use the forecast for the nearest city; old model runs also have the airport itself
        sources = {s: {k: others.get(s, {}).get(k) or table[v[2]] for k, v in STATIONS.items() if v[2] in table}
                   for s, table in cities.items()}
        forecasts.append({"stamp": path.stem, "issued": issued, "start": start, "data": data,
                          # the first Grok forecast was published before methods were tagged
                          "method": data.get("method") or (2 if data.get("model_review") else 1),
                          "cities": cities, "sources": sources, "hourly_snow": hourly, "grid": [rows_from_frames(f) for f in data["grid"]]})
    forecasts.sort(key=lambda f: f["issued"])
    for folder, fmt in ((RUNS, None), (GUIDANCE, None), (SNOW, "%Y%m%d%H")):
        for path in folder.glob("*.json"):
            when = parse(path.stem[-13:] + ":00") if fmt is None else \
                dt.datetime.strptime(path.stem, fmt).replace(tzinfo=dt.timezone.utc)
            if now - when > dt.timedelta(days=DAYS + 2):
                path.unlink()
    results, types, maps, methods = {}, {}, [], []
    first_map = None
    if forecasts:  # earliest time a full 24 h period (ending 12 UTC) after publishing can be scored
        issued = min(f["issued"] for f in forecasts)
        begin = issued.replace(hour=12, minute=0, second=0, microsecond=0)
        begin += 24 * HOUR if begin < issued else 0 * HOUR
        first_map = (begin + 36 * HOUR).isoformat()
    if forecasts:
        first = min(f["start"] for f in forecasts)
        obs = observations(download(list(STATIONS), first - 2 * HOUR, now))
        snow, maps = daily(forecasts, obs, now)
        for method in sorted({f["method"] for f in forecasts}, reverse=True):
            group = [f for f in forecasts if f["method"] == method]
            results[method], types[method] = score(group, obs, now, snow)
            methods.append({"id": method, "name": METHODS.get(method, f"Method {method}"), "forecasts": len(group),
                            "first": group[0]["issued"].isoformat(), "last": group[-1]["issued"].isoformat(),
                            "without_grok": sum(f["data"].get("forecaster") == "blend" for f in group)})
        STORMS.write_text(json.dumps(keep_storms(storm_cards(forecasts, obs, now), forecasts), separators=(",", ":")))
    (ROOT / "site" / "verify.json").write_text(json.dumps(
        {"updated": now.isoformat(timespec="minutes"), "days": DAYS, "min_days": MIN_DAYS, "forecasts": len(forecasts),
         "methods": methods, "results": results, "types": types, "maps": maps, "first_map": first_map},
        separators=(",", ":")))
    print(f"scored {len(forecasts)} forecasts, {len(maps)} map days; first map day possible after {first_map}")

if __name__ == "__main__":
    main()