"""
Build site/data.json. Grok acts as the forecaster: it reviews the NWS and raw model data, then issues its
own numbers for every anchor place and period, and the maps are drawn from those numbers.
"""
import json, math, os, re, sys, time, random, datetime as dt
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests

# Reads the .env file for local runs; GitHub Actions passes real environment variables instead
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

SITE = Path(__file__).resolve().parent.parent / "site"
GUIDANCE = SITE.parent / "data" / "guidance"  # what every source said at publish time, for verify.py
# Raise this whenever the way forecasts are made changes, and name it in verify.py: scores are kept apart by method.
# 1 = blend with small Grok adjustments (not tagged), 2 = Grok issues the forecast
METHOD = 2
MENU = ["gfs_seamless", "ecmwf_ifs025", "gem_seamless", "icon_seamless"]
PRODUCTS = ["precip", "gust", "temp"]  # precip = snow, ice and rain together
VARS = ["temperature_2m", "relative_humidity_2m", "precipitation", "wind_gusts_10m",
        "wind_speed_10m", "wind_direction_10m", "temperature_850hPa", "cloud_cover"]
LATS = [36.5 + .5 * i for i in range(13)]
LONS = [-82.75 + .5 * i for i in range(20)]
CITIES = {"Washington": (38.9, -77.04), "Philadelphia": (39.95, -75.16), "Richmond": (37.54, -77.44),
          "Pittsburgh": (40.44, -79.99), "Roanoke": (37.27, -79.94), "Atlantic City": (39.37, -74.45),
          "Norfolk": (36.85, -76.29), "Scranton": (41.41, -75.66), "Davis WV": (39.13, -79.47)}
CITIES.update({"Baltimore": (39.29, -76.61), "Harrisburg": (40.27, -76.88), "Allentown": (40.60, -75.49),
    "State College": (40.79, -77.86), "Erie": (42.13, -80.09), "New York": (40.71, -74.01),
    "Trenton": (40.22, -74.76), "Dover": (39.16, -75.52), "Ocean City": (38.34, -75.08),
    "Hagerstown": (39.64, -77.72), "Winchester": (39.18, -78.16), "Charlottesville": (38.03, -78.48),
    "Lynchburg": (37.41, -79.14), "Charleston WV": (38.35, -81.63), "Morgantown": (39.63, -79.96),
    "Bristol": (36.60, -82.19)})
# Extra places Grok forecasts so the maps have no large gaps between cities; not shown on the site
ANCHORS = CITIES | {"Beckley WV": (37.78, -81.19), "Parkersburg WV": (39.27, -81.56), "Youngstown OH": (41.10, -80.65),
    "Bradford PA": (41.96, -78.64), "Williamsport PA": (41.24, -77.00), "Binghamton NY": (42.10, -75.91),
    "Poughkeepsie NY": (41.70, -73.92), "Danville VA": (36.59, -79.40), "Emporia VA": (36.69, -77.54)}
STATIONS = ["KDCA", "KPHL", "KRIC", "KPIT", "KROA", "KACY"]
UA = {"User-Agent": os.getenv("CONTACT") or "RAIny-forecast (set CONTACT)"}
STEP = 3
SPAN = 168  # every run covers the full 7 days
HOURLY = 48  # also kept hour by hour, so the next 24 hours stay covered until the following run
# Grok forecasts 12 h periods for the first 3 days, then 24 h periods
PERIODS = [(h, h + 12) for h in range(0, 72, 12)] + [(h, h + 24) for h in range(72, SPAN, 24)]
# What Grok forecasts for each period, with the physical limits we accept
LIMITS = {"snow": (0, 40), "ice": (0, 3), "rain": (0, 12), "gust": (0, 130), "high": (-40, 115), "low": (-40, 115)}
TRACE = {"snow": .05, "ice": .005, "rain": .005}  # smaller period amounts count as dry
NWS_WEIGHT = 0.6

def get(url, wait=65, timeout=60, **kw):
    """
    GET a URL, retrying on timeouts, dropped connections, 429 and 5xx. Returns the JSON object.
    """
    for attempt in range(4):
        last = attempt == 3
        try:
            r = requests.get(url, timeout=timeout, **kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            if last:
                raise
            print(f"retrying {url}: {type(e).__name__}")
            time.sleep(wait)
            continue
        if not last and (r.status_code == 429 or r.status_code >= 500):
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.json()

def fetch(points, models, hours, variables=VARS):
    """
    Fetch raw model data for many points, in batches of 25.
    Returns a list of JSON objects, one per point.
    """
    out = []
    for i in range(0, len(points), 25):  # smaller batches answer faster
        b = points[i:i + 25]
        j = get("https://api.open-meteo.com/v1/forecast", timeout=120, params={
            "latitude": ",".join(str(p[0]) for p in b), "longitude": ",".join(str(p[1]) for p in b),
            "hourly": ",".join(variables), "models": ",".join(models), "forecast_hours": hours,
            "wind_speed_unit": "mph", "timezone": "GMT"})
        out += j if isinstance(j, list) else [j]
        time.sleep(15)
    return out

def mock(points, models, hours):
    """
    Return fake model data for testing
    """
    now = dt.datetime.now(dt.timezone.utc)
    hrs = [(now + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(hours)]
    out = []
    for la, lo in points:
        h = {"time": hrs}
        for m in models:
            base = [(-78 - lo) * .5 + (39 - la) + random.random(), 92, 1.2, 30 + (lo + 83) * 3, 18, 20, (lo + 79) * 2, 60]
            for v, val in zip(VARS, base):
                h[f"{v}_{m}"] = [val] * hours
        out.append({"hourly": h})
    return out

def snow_inches(t, rh, mm):
    """
    Our own snow estimate: Stull wet-bulb decides rain vs snow, temperature sets the ratio.
    """
    tw = (t * math.atan(.151977 * (rh + 8.313659) ** .5) + math.atan(t + rh) - math.atan(rh - 1.676331)
          + .00391838 * rh ** 1.5 * math.atan(.023101 * rh) - 4.686035)
    frac = min(1, max(0, (1.3 - tw) / 1.6))
    return mm / 25.4 * frac * snow_ratio(t)

def nws_series(point):
    """
    NWS gridpoint numbers for one point, as {variable: {UTC hour: value}}. Empty outside NWS coverage.
    """
    names = {"temperature": "t", "relativeHumidity": "rh", "quantitativePrecipitation": "p",
             "windGust": "g", "windSpeed": "s", "windDirection": "d", "skyCover": "sky", "snowfallAmount": "sn"}
    try:
        meta = get(f"https://api.weather.gov/points/{point[0]:.4f},{point[1]:.4f}", wait=3, headers=UA)
        url = meta["properties"].get("forecastGridData")
        if not url:  # offshore: NWS has no land grid here
            return {}
        props = get(url, wait=3, headers=UA)["properties"]
        out = {}
        for name, key in names.items():
            out[key] = {}
            for item in props.get(name, {}).get("values", []):
                if item["value"] is None:
                    continue
                start, dur = item["validTime"].split("/")
                m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?)?", dur)
                n = max(1, int(m[1] or 0) * 24 + int(m[2] or 0))
                t0 = dt.datetime.fromisoformat(start).astimezone(dt.timezone.utc)
                amount = key in ("p", "sn")
                value = item["value"] / n if amount else item["value"]  # spread amounts over their hours
                if key in ("g", "s"):
                    value *= .621371  # km/h to mph
                for h in range(n):
                    out[key][(t0 + dt.timedelta(hours=h + amount)).strftime("%Y-%m-%dT%H:00")] = value
        return out
    except Exception as e:
        if getattr(getattr(e, "response", None), "status_code", None) != 404:  # 404 = outside coverage
            print("NWS request failed", point, e)
        return {}

def wind_uv(speed, direction):
    """
    Convert wind speed and direction to u and v components.
    """
    return -speed * math.sin(math.radians(direction)), -speed * math.cos(math.radians(direction))

def process(raw, models, hours, nws=None, step=STEP):
    """
    Blend NWS numbers with raw models hour by hour, then apply our own precipitation typing.
    Returns one frame per step, with running totals for snow, ice and rain.
    """
    h, frames, nws = raw["hourly"], [], nws or {}
    total = {"snow": 0.0, "ice": 0.0, "rain": 0.0, "liq": 0.0}  # liq: all precip as water
    mean = lambda xs: sum(xs) / len(xs) if xs else None

    def blend(n, m):
        """
        Blend NWS and model numbers, favoring NWS. If one is missing, use the other.
        """
        return m if n is None else n if m is None else NWS_WEIGHT * n + (1 - NWS_WEIGHT) * m

    for start in range(0, hours, step):
        gust, temps, skies, winds = 0.0, [], [], []
        for i in range(start, min(start + step, len(h["time"]))):
            hour = h["time"][i]
            col = {x: [v for m in models if (v := (h.get(f"{x}_{m}") or [None] * hours)[i]) is not None]
                   for x in VARS}
            pick = lambda key, var: blend(nws.get(key, {}).get(hour), mean(col[var]))
            t, rh = pick("t", "temperature_2m"), pick("rh", "relative_humidity_2m")
            liquid, sky = pick("p", "precipitation"), pick("sky", "cloud_cover")
            g = pick("g", "wind_gusts_10m")
            uv = [wind_uv(s, d) for s, d in zip(col["wind_speed_10m"], col["wind_direction_10m"])]
            u, v = mean([a for a, _ in uv]), mean([b for _, b in uv])
            if hour in nws.get("s", {}) and hour in nws.get("d", {}):
                nu, nv = wind_uv(nws["s"][hour], nws["d"][hour])
                u, v = blend(nu, u), blend(nv, v)
            if t is not None:
                temps.append(t * 9 / 5 + 32)
            if None not in (t, rh, liquid):
                t850 = mean(col["temperature_850hPa"])
                warm_aloft = t850 is not None and t850 > 1.5
                snow = 0 if warm_aloft else snow_inches(t, rh, liquid)
                ice = liquid / 25.4 if warm_aloft and t <= 0 else 0
                total["snow"] += snow
                total["liq"] += liquid / 25.4
                total["ice"] += ice
                # whatever did not fall as snow or ice is rain, including the rain half of a mix
                total["rain"] += 0 if ice else max(0, liquid / 25.4 - snow / snow_ratio(t))
            if sky is not None:
                skies.append(sky)
            if u is not None:
                winds.append((u, v))
            gust = max(gust, g or 0)
        frames.append({**{k: round(x, 2) for k, x in total.items()}, "gust": gust,
                       # temp is the average of the step; hi and lo are its warmest and coldest hour
                       "temp": mean(temps) or 0, "hi": max(temps, default=0), "lo": min(temps, default=0),
                       "sky": round(mean(skies) or 0),
                       "u": round(mean([a for a, _ in winds]) or 0, 1),
                       "v": round(mean([b for _, b in winds]) or 0, 1)})
    return frames

def observations():
    """
    Fetch the latest observations from NWS stations, in SI units.
    """
    obs = {}
    for s in STATIONS:
        try:
            p = get(f"https://api.weather.gov/stations/{s}/observations/latest", headers=UA)["properties"]
            obs[s] = {k: p[k]["value"] for k in ("temperature", "windGust", "barometricPressure")}
            obs[s]["time"] = p["timestamp"]
        except Exception as e:
            print("obs failed", s, e)
    return obs

def ask(prompt):
    """
    One call to xAI's Responses API; returns the JSON object in the reply.
    """
    r = requests.post("https://api.x.ai/v1/responses", timeout=900,
        headers={"Authorization": f"Bearer {os.environ['XAI_API_KEY']}"},
        json={"model": os.getenv("XAI_MODEL") or "grok-4.7", "input": prompt, "store": False})
    r.raise_for_status()
    text = "".join(c.get("text", "") for item in r.json()["output"] if item.get("type") == "message"
                   for c in item["content"] if c.get("type") == "output_text")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])

def alerts():
    """
    Fetch active weather alerts for the specified area.
    """
    try:
        # status=actual leaves out the test messages NWS sends to check its systems
        j = get("https://api.weather.gov/alerts/active", headers=UA,
                params={"area": "VA,WV,MD,DE,DC,PA,NJ", "status": "actual"})
        return sorted({f["properties"]["event"] for f in j["features"]})
    except Exception as e:
        print("alerts failed", e)
        return []

def snow_ratio(t):
    """
    Inches of snow per inch of water at a temperature in C.
    """
    return min(14, max(7, 7 - (t - .5) * .82))

def period_values(frames, step=STEP):
    """
    Snow, ice and rain amounts, peak gust, high and low in each of the PERIODS the frames cover.
    """
    out = []
    for a, b in PERIODS:
        if b > len(frames) * step:
            break
        part = frames[a // step:b // step]
        before = frames[a // step - 1] if a else {}
        out.append({**{k: round(part[-1][k] - before.get(k, 0), 2) for k in TRACE},
                    "gust": max(f["gust"] for f in part), "high": max(f["hi"] for f in part), "low": min(f["lo"] for f in part)})
    return out

def guidance(raw, nws):
    """
    Each source on its own at one place: {source: [[snow, ice, rain, gust, high, low] per period]}.
    Values are None where the source has no data, so a missing forecast never looks like a dry one.
    """
    h, out = raw["hourly"], {}
    for source in MENU + ["NWS"]:
        is_nws = source == "NWS"
        rows = []
        for (a, b), row in zip(PERIODS, period_values(process(raw, [] if is_nws else [source], SPAN, nws if is_nws else None))):
            def known(key, var):
                column = h.get(f"{var}_{source}") or [None] * SPAN
                values = [nws.get(key, {}).get(t) for t in h["time"][a:b]] if is_nws else column[a:b]
                return sum(v is not None for v in values) >= .75 * (b - a)
            temp = known("t", "temperature_2m")
            wet = temp and known("rh", "relative_humidity_2m") and known("p", "precipitation")
            ok = {"snow": wet, "ice": wet, "rain": wet, "gust": known("g", "wind_gusts_10m"), "high": temp, "low": temp}
            rows.append([None if not ok[k] else row[k] if k in TRACE else round(row[k]) for k in LIMITS])
        if any(v is not None for row in rows for v in row):
            out[source] = rows
    return out

def source_steps(raw, source, nws):
    """
    One source's own forecast at one place, unblended: [temp F, peak gust mph, precip inches] per step.
    None where the source has no data.
    """
    times = raw["hourly"]["time"]
    if source == "NWS":
        columns = [[nws.get(k, {}).get(t) for t in times] for k in ("t", "g", "p")]
    else:
        columns = [raw["hourly"].get(f"{v}_{source}") or [None] * len(times)
                   for v in ("temperature_2m", "wind_gusts_10m", "precipitation")]
    change = (lambda v: round(sum(v) / len(v) * 9 / 5 + 32, 1), lambda v: round(max(v), 1),
              lambda v: round(sum(v) / 25.4, 3))
    return [[None if None in (part := column[i:i + STEP]) else f(part) for f, column in zip(change, columns)]
            for i in range(0, SPAN, STEP)]

def source_snow(raw, source, nws, snow):
    """
    One source's own snowfall in inches for each hour from the start, not our estimate. It stays hourly so that
    daily totals are exact: 3 h periods would blur snow across the 12 UTC start of the observed day.
    """
    if source == "NWS":
        fell, unit = nws.get("sn", {}), 25.4  # mm
    else:
        h = snow["hourly"] if snow else {"time": []}
        fell, unit = dict(zip(h["time"], h.get(f"snowfall_{source}") or [])), 2.54  # cm
    t0 = dt.datetime.fromisoformat(raw["hourly"]["time"][0])
    # an amount stamped 13:00 fell between 12:00 and 13:00
    values = [fell.get((t0 + dt.timedelta(hours=i + 1)).strftime("%Y-%m-%dT%H:00")) for i in range(SPAN)]
    return [None if v is None else round(v / unit, 3) for v in values]

def save_guidance(stamp, raw, nws, blend, snow):
    """
    Save what every source and the plain blend said at each city, so verify.py can score them against us later.
    """
    sources = {source: {n: source_steps(r, source, w) for n, r, w in zip(CITIES, raw, nws)} for source in MENU + ["NWS"]}
    hourly = {source: {n: source_snow(r, source, w, s) for n, r, w, s in zip(CITIES, raw, nws, snow)} for source in sources}
    keep = ("snow", "ice", "rain", "gust", "temp")
    GUIDANCE.mkdir(parents=True, exist_ok=True)
    (GUIDANCE / f"{stamp}.json").write_text(json.dumps({
        "sources": sources, "hourly_snow": hourly, "blend": {n: [{k: f[k] for k in keep} for f in frames] for n, frames in zip(CITIES, blend)}},
        separators=(",", ":")))

def read_forecast(reply):
    """
    Check Grok's numbers: {place: [{field: value} or None per period]}. Raises if too much is missing.
    """
    out, good = {}, 0
    for name in ANCHORS:
        rows = reply["forecast"].get(name)
        rows = rows if isinstance(rows, list) and len(rows) == len(PERIODS) else [None] * len(PERIODS)
        out[name] = []
        for row in rows:
            try:
                values = dict(zip(LIMITS, map(float, row), strict=True))
                if not all(map(math.isfinite, values.values())):
                    raise ValueError("not a number")
            except (TypeError, ValueError):
                out[name].append(None)
                continue
            values = {k: min(hi, max(lo, values[k])) for k, (lo, hi) in LIMITS.items()}
            values["low"], values["high"] = sorted((values["low"], values["high"]))
            out[name].append(values)
            good += 1
    if good < .8 * len(ANCHORS) * len(PERIODS):
        raise ValueError(f"only {good} of {len(ANCHORS) * len(PERIODS)} forecast rows are usable")
    return out

def grok_forecast(start, sources, obs, active):
    """
    Grok reviews every source, then issues its own forecast. Returns (its notes, its numbers).
    """
    t0 = dt.datetime.fromisoformat(start)
    at = lambda hour: (t0 + dt.timedelta(hours=hour)).strftime("%a %d %H")
    prompt = (
        "You are the chief meteorologist for a Mid-Atlantic forecast site. The forecast maps are drawn from the "
        "numbers you issue, so this is your forecast, not a summary of the models.\n"
        "First review the guidance: compare the models and the National Weather Service (NWS) at each place, note "
        "where they agree, find outliers, and check the first period against the observations and active alerts. "
        "Consider storm track and timing, rain/snow line, cold air damming, elevation, upslope and lake-effect snow, "
        "coastal influence, downslope drying and each model's known biases.\n"
        "Then make your own forecast for every place and every period. Do not just average the guidance or copy "
        "one source: weigh it, and depart from it where your judgment says so. Keep neighboring places and "
        "consecutive periods physically consistent, and stay near the consensus when you have no reason to leave it.\n"
        f"Each row is [{', '.join(LIMITS)}] for one period: snow, ice and rain are inches falling in that period only "
        "(rain excludes the water in snow and ice), gust is the peak in mph, high and low are the warmest and "
        "coldest hourly temperature in F. null means the source has no data, not zero.\n"
        'Reply with JSON only: {"model_review": str under 120 words on how the models differ and which you '
        'trusted, "forecast": {place: [one row per period, in order]}, "headline": str, '
        '"discussion": str under 120 words for the public describing your forecast, '
        f'"confidence": "low"|"moderate"|"high"}}. Include all {len(ANCHORS)} places with exactly {len(PERIODS)} '
        "rows of 6 numbers each, never null. Do not invent observations.\n"
        + json.dumps({"periods_utc": [f"{at(a)}Z to {at(b)}Z" for a, b in PERIODS],
                      "places": {n: {"lat": la, "lon": lo, "guidance": g} for (n, (la, lo)), g in zip(ANCHORS.items(), sources)},
                      "observations (SI units)": obs, "active_alerts": active}, separators=(",", ":")))
    for attempt in range(2):
        try:
            reply = ask(prompt)
            return reply, read_forecast(reply)
        except Exception as e:
            if attempt:
                raise
            print("Grok forecast failed, trying once more:", repr(e))

def reshape(frames, targets, step=STEP):
    """
    Rebuild one point's frames so every period matches its target values. The model blend only decides
    how each amount is spread over the hours within the period.
    """
    out, total = [], dict.fromkeys(["snow", "ice", "rain", "liq"], 0.0)
    for (a, b), base, want in zip(PERIODS, period_values(frames, step), targets):
        ids = range(a // step, b // step)
        steps = {k: [max(0, frames[i][k] - (frames[i - 1][k] if i else 0)) for i in ids] for k in total}
        share = {}
        for k in TRACE:
            shape = next((s for s in (steps[k], steps["liq"]) if sum(s) > 0), [1] * len(ids))
            share[k] = [x / sum(shape) for x in shape]
        spread = base["high"] - base["low"]
        for n, i in enumerate(ids):
            f = dict(frames[i])
            for k in ("temp", "hi", "lo"):
                place = (frames[i][k] - base["low"]) / spread if spread else .5
                f[k] = want["low"] + place * (want["high"] - want["low"])
            f["gust"] = f["gust"] * want["gust"] / base["gust"] if base["gust"] else want["gust"]
            fell = {k: want[k] * share[k][n] for k in TRACE}
            for k in TRACE:
                total[k] += fell[k]
            total["liq"] += fell["rain"] + fell["ice"] + fell["snow"] / snow_ratio((f["temp"] - 32) * 5 / 9)
            out.append(f | {k: round(v, 2) for k, v in total.items()})
    return out

def draw_maps(points, blend, hourly, forecast):
    """
    Turn Grok's numbers into frames, and hourly frames for the first days, for every point. At its anchor places the result is Grok's forecast;
    in between, Grok's departure from the blend is interpolated, which keeps terrain and coastal detail.
    """
    base = [period_values(f) for f in blend]
    where = {p: i for i, p in enumerate(points)}
    change = []  # per period: [(lat, lon, {field: Grok minus blend})]
    for n in range(len(PERIODS)):
        change.append([(*ANCHORS[name], {k: rows[n][k] - base[where[ANCHORS[name]]][n][k] for k in LIMITS})
                       for name, rows in forecast.items() if rows[n]])
    out, out_hourly = [], []
    for (la, lo), frames, hours, values in zip(points, blend, hourly, base):
        targets = []
        for anchors, row in zip(change, values):
            # inverse distance cubed: the nearest anchors dominate, and an anchor gets exactly its own value
            weights = [1 / max(1e-6, math.hypot((lo - x) * .77, la - y)) ** 3 for y, x, _ in anchors]
            size = sum(weights) or 1
            want = {k: row[k] + sum(w * d[k] for w, (_, _, d) in zip(weights, anchors)) / size for k in LIMITS}
            for k, least in TRACE.items():
                want[k] = want[k] if want[k] >= least else 0
            want["gust"] = max(0, want["gust"])
            want["low"], want["high"] = sorted((want["low"], want["high"]))
            targets.append(want)
        out.append(reshape(frames, targets))
        out_hourly.append(reshape(hours, targets, 1))
    return out, out_hourly

def rounded(frames):
    """
    Whole degrees and mph for publishing. Rounding any earlier would be magnified when a period is stretched to fit
    Grok's high and low.
    """
    return [{**f, **{k: round(f[k]) for k in ("gust", "temp", "hi", "lo")}} for f in frames]

def by_hour(frames):
    """
    Hourly frames as short lists for the home page: temperature, gust and sky at each hour, and what falls in the
    hour after it. Amounts that are zero throughout are left out.
    """
    hours = range(len(frames) - 1)
    out = {k: [frames[i][k] for i in hours] for k in ("temp", "gust", "sky")}
    for k in TRACE:
        # totals stamped 13:00 include what fell between 12:00 and 13:00
        fell = [round(frames[i + 1][k] - frames[i][k], 2) for i in hours]
        if any(fell):
            out[k] = fell
    return out

def city_values(frames):
    """
    Calculate summary values for a city based on its forecast frames.
    """
    last = frames[-1]
    return {"snow": round(last["snow"], 1), "ice": round(last["ice"], 2), "rain": round(last["rain"], 1),
            "gust": round(max(f["gust"] for f in frames)), "temp": min(f["lo"] for f in frames)}

def main():
    """
    Main function to orchestrate the forecasting process.
    """
    is_mock = "--mock" in sys.argv
    grid_pts = [(la, lo) for la in LATS for lo in LONS]
    points = grid_pts + list(ANCHORS.values())  # ANCHORS starts with the cities
    raw = (mock if is_mock else fetch)(points, MENU, SPAN)
    if is_mock:
        nws = [{} for _ in points]
    else:
        with ThreadPoolExecutor(4) as pool:
            nws = list(pool.map(nws_series, points))
    print(f"NWS data at {sum(map(bool, nws))} of {len(nws)} points (the rest use models only)")
    frames = [process(r, MENU, SPAN, n) for r, n in zip(raw, nws)]
    hourly = [process(r, MENU, HOURLY, n, 1) for r, n in zip(raw, nws)]
    start = raw[0]["hourly"]["time"][0]
    first = len(grid_pts)
    blend, forecaster = frames[first:], "blend"
    note = {"headline": "Automated model blend", "discussion": "Forecaster unavailable for this run. "
            "The maps show a blend of National Weather Service and model data.", "confidence": "low"}
    if not is_mock:
        try:
            sources = [guidance(r, n) for r, n in zip(raw[first:], nws[first:])]
            reply, forecast = grok_forecast(start, sources, observations(), alerts())
            frames, hourly = draw_maps(points, frames, hourly, forecast)
            note, forecaster = reply, "grok"
            print("model review:", note.get("model_review"))
        except Exception as e:
            print("Grok forecast failed, publishing the model blend:", repr(e))
    frames, hourly, blend = ([rounded(f) for f in group] for group in (frames, hourly, blend))
    for f in (f for point in frames for f in point):
        del f["liq"]  # only needed while forecasting
    data = {"issued": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
            "start": start + "Z", "step": STEP, "lats": LATS, "lons": LONS,
            "method": METHOD, "forecaster": forecaster,  # forecaster is "blend" when Grok was unavailable
            "plan": {"maps": PRODUCTS, "models": MENU, "hours": SPAN},
            "nws_share": round(sum(map(bool, nws)) / len(nws), 2), "grid": frames[:first],
            "cities": [{"name": n, "lat": CITIES[n][0], "lon": CITIES[n][1], **city_values(f), "f": f}
                       for n, f in zip(CITIES, frames[first:])],
            **{k: note.get(k, "") for k in ("headline", "discussion", "confidence", "model_review")}}
    text = json.dumps(data, separators=(",", ":"))  # the archive is for scoring, which does not use the hourly lists
    hours = [by_hour(f) for f in hourly]
    data["grid_hourly"] = hours[:first]
    for city, h in zip(data["cities"], hours[first:]):
        city["h"] = h
    (SITE / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    if not is_mock:
        stamp = data["issued"][:13]
        (SITE / "archive" / f"{stamp}.json").write_text(text)
        try:
            snow = fetch(list(CITIES.values()), MENU, SPAN, ["snowfall"])
        except Exception as e:
            print("model snowfall unavailable, it will not be scored for this run:", repr(e))
            snow = [None] * len(CITIES)
        save_guidance(stamp, raw[first:], nws[first:], blend, snow)

if __name__ == "__main__":
    main()