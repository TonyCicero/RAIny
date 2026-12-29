"""
Score published RAIny forecasts (site/archive) and the model runs available at the same time
against airport observations. Writes site/verify.json for site/accuracy.html.
"""
import csv, io, json, time, datetime as dt
from pathlib import Path
import netCDF4
import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "site" / "archive"
RUNS = ROOT / "data" / "runs"  # downloaded model runs never change, so keep them
MODELS = ["gfs_seamless", "ecmwf_ifs025", "gem_seamless", "icon_seamless"]
# airport: (lat, lon, name of the nearest city in the published forecast)
STATIONS = {"DCA": (38.85, -77.03, "Washington"), "BWI": (39.17, -76.68, "Baltimore"),
    "PHL": (39.87, -75.23, "Philadelphia"), "ACY": (39.45, -74.57, "Atlantic City"),
    "RIC": (37.51, -77.32, "Richmond"), "ORF": (36.90, -76.19, "Norfolk"), "ROA": (37.32, -79.97, "Roanoke"),
    "PIT": (40.49, -80.23, "Pittsburgh"), "MDT": (40.19, -76.76, "Harrisburg"),
    "AVP": (41.34, -75.72, "Scranton"), "ERI": (42.08, -80.18, "Erie")}
DAYS = 30
LEADS = [("0-24 h", 0, 24), ("24-48 h", 24, 48), ("48-72 h", 48, 72), ("3-7 days", 72, 168)]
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

def published(data):
    """RAIny's archived frames as {station: [temp F, gust mph, precip inches, type]}."""
    cities = {c["name"]: c["f"] for c in data["cities"]}
    out = {}
    for station, (_, _, city) in STATIONS.items():
        last, rows = {"snow": 0, "ice": 0, "rain": 0}, []
        for f in cities.get(city, []):
            d = {k: max(0, f[k] - last[k]) for k in last}
            last = f
            ratio = min(14, max(7, 7 - ((f["temp"] - 32) * 5 / 9 - .5) * .82))  # snow back to water
            kind = "ice" if d["ice"] >= .005 else "snow" if d["snow"] >= .05 and d["snow"] / 10 >= d["rain"] \
                else "rain" if d["rain"] >= .005 else None
            rows.append([f["temp"], f["gust"], d["rain"] + d["ice"] + d["snow"] / ratio, kind])
        out[station] = rows
    return out

def model_run(model, issued, points):
    """The newest run of a model that was already out when we published (7 h allows for delivery)."""
    ready = issued - 7 * HOUR
    newest = ready.replace(hour=ready.hour // 6 * 6, minute=0, second=0, microsecond=0)
    for back in (0, 6, 12):
        init = newest - back * HOUR
        path = RUNS / f"{model}_{init:%Y-%m-%dT%H}.json"
        if path.exists():
            run = json.loads(path.read_text())
            if all("snowfall" in run.get(k, {}) for k in points):
                return run
        time.sleep(1)  # stay well inside the free rate limit
        try:
            r = requests.get("https://single-runs-api.open-meteo.com/v1/forecast", timeout=120, params={
                "latitude": ",".join(str(s[0]) for s in points.values()),
                "longitude": ",".join(str(s[1]) for s in points.values()),
                "hourly": "temperature_2m,wind_gusts_10m,precipitation,snowfall", "models": model,
                "run": f"{init:%Y-%m-%dT%H:00}", "forecast_days": 9, "wind_speed_unit": "mph", "timezone": "GMT"})
        except requests.RequestException as e:
            print("run download failed", model, init, e)
            continue
        if r.ok:
            run = dict(zip(points, (x["hourly"] for x in r.json())))
            RUNS.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(run, separators=(",", ":")))
            return run
        print("run not available", model, init, r.status_code, r.text[:200])
    return None

def model_frames(run, start, count, step):
    """Put a model run on the same 3-hour periods as our forecast."""
    out = {}
    for station, h in run.items():
        index = {parse(t): i for i, t in enumerate(h["time"])}
        rows = []
        for n in range(count):
            ids = [index.get(start + HOUR * (n * step + k)) for k in range(step)]
            cols = []
            for name in ("temperature_2m", "wind_gusts_10m", "precipitation"):
                values = [None if i is None else h[name][i] for i in ids]
                cols.append(None if None in values else values)
            t, g, p = cols
            rows.append([t and sum(t) / step * 9 / 5 + 32, g and max(g), None if p is None else sum(p) / 25.4])
        out[station] = rows
    return out

SNOW = ROOT / "data" / "snow"
TO_INCHES = {"m": 39.3701, "meters": 39.3701, "mm": 1 / 25.4, "cm": 1 / 2.54, "in": 1, "inches": 1}

def snow_observed(end, points, now):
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

def snow_between(frames, start, step, a, b):
    """Forecast snow from time a to b, from running totals. None if outside the forecast."""
    if a < start or b > start + HOUR * step * len(frames):
        return None
    totals = [0] + [f["snow"] for f in frames]
    at = lambda t: float(np.interp((t - start) / HOUR / step, range(len(totals)), totals))
    return max(0, at(b) - at(a))

def daily(forecasts, obs, now):
    """
    Score 24 h periods ending 12 UTC: snow for every source, and RAIny's differences for the map.
    """
    samples, maps = {}, {}
    if not forecasts:
        return samples, []
    end = min(f["start"] for f in forecasts).replace(hour=12) + 24 * HOUR
    while end <= now - 12 * HOUR:
        begin = end - 24 * HOUR
        data = forecasts[-1]["data"]
        cities = {f"city:{c['name']}": (c["lat"], c["lon"]) for c in data["cities"]}
        grid = {f"grid:{la},{lo}": (la, lo) for la in data["lats"] for lo in data["lons"]}
        seen = snow_observed(end, {**cities, **grid}, now)
        for fc in forecasts:
            ahead = (begin - fc["issued"]) / HOUR
            lead = next((name for name, a, b in LEADS if a <= ahead < b), None)
            if lead is None:
                continue
            entry = {"end": end.isoformat(), "lead": lead, "run": fc["issued"].isoformat(), "snow": None, "temp": [], "gust": [], "precip": []}
            d = fc["data"]
            if seen:
                for c in d["cities"]:
                    key = f"city:{c['name']}"
                    values = {"RAIny (published)": snow_between(c["f"], fc["start"], d["step"], begin, end)}
                    for model, run in fc["runs"].items():
                        h = run[key]
                        index = {parse(t): i for i, t in enumerate(h["time"])}
                        cm = [h["snowfall"][index[begin + HOUR * k]] if begin + HOUR * k in index else None
                              for k in range(1, 25)]
                        values[model] = None if None in cm else sum(cm) / 2.54
                    truth = seen.get(key)
                    # skip snowless cases, which would make every source look perfect
                    if truth is None or max([truth] + [v for v in values.values() if v is not None]) < .1:
                        continue
                    for source, v in values.items():
                        if v is not None:
                            samples.setdefault(("snow", lead), {}).setdefault(source, {})[(fc["stamp"], key, end)] = (v, truth)
                rows = []
                for j, la in enumerate(d["lats"]):
                    for i, lo in enumerate(d["lons"]):
                        v = snow_between(d["grid"][j * len(d["lons"]) + i], fc["start"], d["step"], begin, end)
                        truth = seen.get(f"grid:{la},{lo}")
                        if v is not None and truth is not None and max(v, truth) >= .1:
                            rows.append([la, lo, round(v, 1), round(truth, 1)])
                entry["snow"] = rows  # empty: verified, and no snow anywhere
            for station, frames in fc["sources"]["RAIny (published)"].items():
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
                    entry["temp"].append([la, lo, round(sum(f[0] for f, _ in pairs) / len(pairs), 1),
                                          round(sum(temps) / len(temps), 1)])
                gusts = [o["gust"] for o in hourly if o["gust"] is not None]
                if gusts:
                    entry["gust"].append([la, lo, max(f[1] for f, _ in pairs), round(max(gusts))])
                rains = [o["rain"] for o in hourly]
                if None not in rains:
                    entry["precip"].append([la, lo, round(sum(f[2] for f, _ in pairs), 2), round(sum(rains), 2)])
            if entry["snow"] is not None or entry["temp"] or entry["precip"]:
                maps[(entry["end"], fc["stamp"])] = entry
        end += 24 * HOUR
    return samples, list(maps.values())

def score(snapshots, obs, now, extra):
    samples, types = dict(extra), {}
    for stamp, snap in snapshots.items():
        start, step, issued = snap["start"], snap["step"], snap["issued"]
        for source, stations in snap["sources"].items():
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
                    key = (stamp, station, n)
                    for i, var in enumerate(("temp", "gust", "precip")):
                        if truth[var] is not None and frame[i] is not None:
                            samples.setdefault((var, lead), {}).setdefault(source, {})[key] = (frame[i], truth[var])
                    kind = observed_type(" ".join(o["wx"] for o in seen))
                    if kind and len(frame) > 3:
                        t = types.setdefault(source, [0, 0])
                        t[0] += frame[3] == kind
                        t[1] += 1
    results = {}
    for (var, lead), by_source in samples.items():
        # compare like with like: only cases that every well-covered source forecast
        most = max(len(v) for v in by_source.values())
        fair = {s: v for s, v in by_source.items() if len(v) >= .8 * most}
        common = set.intersection(*(set(v) for v in fair.values()))
        if not common:
            continue
        for source, values in fair.items():
            pairs = [values[k] for k in common]
            row = {"n": len(pairs), "mae": round(sum(abs(f - o) for f, o in pairs) / len(pairs), 3),
                   "bias": round(sum(f - o for f, o in pairs) / len(pairs), 3)}
            if var == "precip":  # did it call wet vs dry correctly?
                wet = [(f >= .01, o >= .01) for f, o in pairs]
                hits, events = sum(f and o for f, o in wet), sum(f or o for f, o in wet)
                row["csi"] = round(hits / events, 2) if events else None
            results.setdefault(var, {}).setdefault(lead, {})[source] = row
    return results, {s: {"n": n, "pct": round(100 * c / n)} for s, (c, n) in types.items()}

def main():
    now = dt.datetime.now(dt.timezone.utc)
    snapshots, forecasts = {}, []
    for path in sorted(ARCHIVE.glob("*.json")):
        data = json.loads(path.read_text())
        issued = parse(data["issued"][:16])
        if now - issued > dt.timedelta(days=DAYS):
            continue
        sources = {"RAIny (published)": published(data)}
        count = max(map(len, sources["RAIny (published)"].values()), default=0)
        start = parse(data["start"][:16])
        points = {**{k: v[:2] for k, v in STATIONS.items()},
                  **{f"city:{c['name']}": (c["lat"], c["lon"]) for c in data["cities"]}}
        runs = {}
        for model in MODELS:
            run = model_run(model, issued, points)
            if run:
                runs[model] = run
                sources[model] = model_frames({k: run[k] for k in STATIONS}, start, count, data["step"])
        snapshots[path.stem] = {"issued": issued, "start": start, "step": data["step"], "sources": sources}
        forecasts.append({**snapshots[path.stem], "stamp": path.stem, "data": data, "runs": runs})
    for folder, fmt in ((RUNS, None), (SNOW, "%Y%m%d%H")):
        for path in folder.glob("*.json"):
            when = parse(path.stem[-13:] + ":00") if fmt is None else \
                dt.datetime.strptime(path.stem, fmt).replace(tzinfo=dt.timezone.utc)
            if now - when > dt.timedelta(days=DAYS + 2):
                path.unlink()
    results, types, maps = {}, {}, []
    first_map = None
    if forecasts:  # earliest time a full 24 h period (ending 12 UTC) after publishing can be scored
        issued = min(f["issued"] for f in forecasts)
        begin = issued.replace(hour=12, minute=0, second=0, microsecond=0)
        begin += 24 * HOUR if begin < issued else 0 * HOUR
        first_map = (begin + 36 * HOUR).isoformat()
    if snapshots:
        first = min(s["start"] for s in snapshots.values())
        obs = observations(download(list(STATIONS), first - 2 * HOUR, now))
        forecasts.sort(key=lambda f: f["issued"])
        snow, maps = daily(forecasts, obs, now)
        results, types = score(snapshots, obs, now, snow)
    (ROOT / "site" / "verify.json").write_text(json.dumps(
        {"updated": now.isoformat(timespec="minutes"), "days": DAYS, "forecasts": len(snapshots),
         "results": results, "types": types, "maps": maps, "first_map": first_map}, separators=(",", ":")))
    print(f"scored {len(snapshots)} forecasts, {len(maps)} map days; first map day possible after {first_map}")

if __name__ == "__main__":
    main()