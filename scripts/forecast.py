"""
Build site/data.json from NWS and raw model data, then let Grok review it.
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
MENU = ["gfs_seamless", "ecmwf_ifs025", "gem_seamless", "icon_seamless"]
PRODUCTS = ["precip", "gust", "temp"]  # precip = snow, ice and rain together
DEFAULT = {"maps": ["precip", "gust", "temp"], "models": MENU[:3], "hours": 48, "reason": "Default plan."}
VARS = ["temperature_2m", "relative_humidity_2m", "precipitation", "wind_gusts_10m",
        "wind_speed_10m", "wind_direction_10m", "temperature_850hPa", "cloud_cover"]
LATS = [36.5 + .5 * i for i in range(13)]
LONS = [-82.75 + .5 * i for i in range(20)]
CITIES = {"Washington": (38.9, -77.04), "Philadelphia": (39.95, -75.16), "Richmond": (37.54, -77.44),
          "Pittsburgh": (40.44, -79.99), "Roanoke": (37.27, -79.94), "Atlantic City": (39.37, -74.45),
          "Norfolk": (36.85, -76.29), "Scranton": (41.41, -75.66), "Davis WV": (39.13, -79.47)}
SCAN = dict(CITIES)  # the planning sample stays small
CITIES.update({"Baltimore": (39.29, -76.61), "Harrisburg": (40.27, -76.88), "Allentown": (40.60, -75.49),
    "State College": (40.79, -77.86), "Erie": (42.13, -80.09), "New York": (40.71, -74.01),
    "Trenton": (40.22, -74.76), "Dover": (39.16, -75.52), "Ocean City": (38.34, -75.08),
    "Hagerstown": (39.64, -77.72), "Winchester": (39.18, -78.16), "Charlottesville": (38.03, -78.48),
    "Lynchburg": (37.41, -79.14), "Charleston WV": (38.35, -81.63), "Morgantown": (39.63, -79.96),
    "Bristol": (36.60, -82.19)})
STATIONS = ["KDCA", "KPHL", "KRIC", "KPIT", "KROA", "KACY"]
UA = {"User-Agent": os.getenv("CONTACT") or "RAIny-forecast (set CONTACT)"}
STEP = 3
SPAN = 168  # the app shows 7 days; Grok picks how much of it the map covers, enough for the whole storm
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

def fetch(points, models, hours):
    """
    Fetch raw model data for many points, in batches of 25.
    Returns a list of JSON objects, one per point.
    """
    out = []
    for i in range(0, len(points), 25):  # smaller batches answer faster
        b = points[i:i + 25]
        j = get("https://api.open-meteo.com/v1/forecast", timeout=120, params={
            "latitude": ",".join(str(p[0]) for p in b), "longitude": ",".join(str(p[1]) for p in b),
            "hourly": ",".join(VARS), "models": ",".join(models), "forecast_hours": hours,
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
    ratio = min(14, max(7, 7 - (t - .5) * .82))
    return mm / 25.4 * frac * ratio

def nws_series(point):
    """
    NWS gridpoint numbers for one point, as {variable: {UTC hour: value}}. Empty outside NWS coverage.
    """
    names = {"temperature": "t", "relativeHumidity": "rh", "quantitativePrecipitation": "p",
             "windGust": "g", "windSpeed": "s", "windDirection": "d", "skyCover": "sky"}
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
                value = item["value"] / n if key == "p" else item["value"]  # spread precip over its hours
                if key in ("g", "s"):
                    value *= .621371  # km/h to mph
                for h in range(n):
                    out[key][(t0 + dt.timedelta(hours=h + (key == "p"))).strftime("%Y-%m-%dT%H:00")] = value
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

def process(raw, models, hours, nws=None):
    """
    Blend NWS numbers with raw models hour by hour, then apply our own precipitation typing.
    """
    h, frames, nws = raw["hourly"], [], nws or {}
    total = {"snow": 0.0, "ice": 0.0, "rain": 0.0, "liq": 0.0}  # liq: all precip as water
    mean = lambda xs: sum(xs) / len(xs) if xs else None

    def blend(n, m):
        """
        Blend NWS and model numbers, favoring NWS. If one is missing, use the other.
        """
        return m if n is None else n if m is None else NWS_WEIGHT * n + (1 - NWS_WEIGHT) * m

    for start in range(0, hours, STEP):
        gust, temps, skies, winds = 0.0, [], [], []
        for i in range(start, min(start + STEP, len(h["time"]))):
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
                ratio = min(14, max(7, 7 - (t - .5) * .82))
                total["rain"] += 0 if ice else max(0, liquid / 25.4 - snow / ratio)
            if sky is not None:
                skies.append(sky)
            if u is not None:
                winds.append((u, v))
            gust = max(gust, g or 0)
        frames.append({**{k: round(x, 2) for k, x in total.items()}, "gust": round(gust),
                       "temp": round(mean(temps) or 0), "sky": round(mean(skies) or 0),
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
        j = get("https://api.weather.gov/alerts/active", params={"area": "VA,WV,MD,DE,DC,PA,NJ"}, headers=UA)
        return sorted({f["properties"]["event"] for f in j["features"]})
    except Exception as e:
        print("alerts failed", e)
        return []

def storm_hours(frames_by_city):
    """
    Hours from now until the storm ends at the last affected city. 0 if none starts within 72 h.
    A lull of up to 9 hours still counts as the same storm.
    """
    def active(i):
        for f in frames_by_city:
            d = {k: f[i][k] - (f[i - 1][k] if i else 0) for k in ("snow", "ice", "rain")}
            if d["snow"] >= .1 or d["ice"] >= .01 or d["rain"] >= .05 or f[i]["gust"] >= 40:
                return True
        return False

    end = None
    for i in range(len(frames_by_city[0])):
        if end is None and i * STEP >= 72:
            break
        if end is not None and i - end > 9 // STEP + 1:
            break
        if active(i):
            end = i
    return 0 if end is None else (end + 1) * STEP

def timeline(frames_by_city):
    """
    The heaviest amounts at any sample city in each 6 h block, so Grok can see when the storm starts and ends.
    """
    out, size = [], 6 // STEP
    for start in range(0, len(frames_by_city[0]), size):
        row = {"hours": f"{start * STEP}-{(start + size) * STEP}"}
        for k in ("snow", "ice", "rain"):
            row[k] = round(max(f[min(start + size, len(f)) - 1][k] - (f[start - 1][k] if start else 0)
                               for f in frames_by_city), 2)
        row["gust"] = max(x["gust"] for f in frames_by_city for x in f[start:start + size])
        out.append(row)
    return out

def scan(is_mock):
    """
    Small sample of every model: 72 h totals show the model spread, a 7-day timeline shows storm timing.
    """
    raw = (mock if is_mock else fetch)(list(SCAN.values()), MENU, SPAN)
    spread = {}
    for m in MENU:
        spread[m] = {}
        for n, r in zip(SCAN, raw):
            f = process(r, [m], SPAN)[:72 // STEP]
            spread[m][n] = f[-1] | {"gust": max(x["gust"] for x in f), "temp": min(x["temp"] for x in f)}
    blended = [process(r, MENU, SPAN) for r in raw]
    return {"spread": spread, "timeline": timeline(blended), "storm_ends_hour": storm_hours(blended)}

def plan(summary, active):
    """
    Ask Grok to pick maps, models and a map duration for this cycle's work.
    """
    p = ask("You are the chief meteorologist for a Mid-Atlantic forecast site. Decide this cycle's work. "
            f"Choose 1-4 maps from {PRODUCTS}, 1-4 models from {MENU}, and the map duration in hours "
            f"(a multiple of {STEP}, from 24 to {SPAN}). The duration must cover the full storm, from now until "
            "precipitation and strong wind have ended everywhere in the region. With no storm, use 48. "
            "Favor hazards. Skip maps with nothing to show. Reply with JSON only: "
            '{"maps": [], "models": [], "hours": n, "reason": str under 50 words}.\n'
            + json.dumps({"sample (snow/ice/rain inches, gust mph, temp F is the minimum)": summary,
                          "alerts": active}))
    try:
        hours = math.ceil(float(p["hours"]) / STEP) * STEP
    except (KeyError, TypeError, ValueError, OverflowError):
        hours = DEFAULT["hours"]
    return {"maps": [m for m in p["maps"] if m in PRODUCTS][:4] or DEFAULT["maps"],
            "models": [m for m in p["models"] if m in MENU] or DEFAULT["models"],
            "hours": min(SPAN, max(24, hours)), "reason": str(p.get("reason", ""))}

def review(cities, obs, choice):
    """
    Ask Grok to review our blended numbers and current observations, then make its own call.
    """
    return ask("You are the chief meteorologist. Below are our blended numbers per city and current "
               "observations (SI units). Make your own call. Reply with JSON only: "
               '{"headline": str, "discussion": str under 120 words, "confidence": "low"|"moderate"|"high", '
               '"adjustments": [{"lat": n, "lon": n, "radius": degrees, "product": "snow"|"ice"|"rain"|"gust", '
               '"factor": 0.7-1.3}]}. Do not invent observations.\n'
               + json.dumps({"plan": choice, "cities": cities, "observations": obs}))

def adjust(points, grid, adjustments):
    """
    Adjust the blended forecast based on expert input.
    """
    for (la, lo), frames in zip(points, grid):
        scale = dict.fromkeys(["snow", "ice", "rain", "gust"], 1.0)
        for a in adjustments:
            if a.get("product") in scale:
                w = math.exp(-(math.hypot((lo - a["lon"]) * .77, la - a["lat"]) / max(.2, a["radius"])) ** 2)
                scale[a["product"]] *= 1 + (min(1.3, max(.7, float(a["factor"]))) - 1) * w
        for f in frames:
            for k, s in scale.items():
                f[k] = round(f[k] * min(1.3, max(.7, s)), 2)

def city_values(frames):
    """
    Calculate summary values for a city based on its forecast frames.
    """
    last = frames[-1]
    return {"snow": round(last["snow"], 1), "ice": round(last["ice"], 2), "rain": round(last["rain"], 1),
            "gust": round(max(f["gust"] for f in frames)), "temp": min(f["temp"] for f in frames)}

def main():
    """
    Main function to orchestrate the forecasting process.
    """
    is_mock = "--mock" in sys.argv
    choice = dict(DEFAULT)
    if not is_mock:
        try:
            choice = plan(scan(False), alerts())
        except Exception as e:
            print("planning failed, using default:", e)
    print("plan:", choice)
    models, hours = choice["models"], SPAN
    grid_pts = [(la, lo) for la in LATS for lo in LONS]
    points = grid_pts + list(CITIES.values())
    raw = (mock if is_mock else fetch)(points, models, hours)
    if is_mock:
        nws = [{} for _ in points]
    else:
        with ThreadPoolExecutor(4) as pool:
            nws = list(pool.map(nws_series, points))
    print(f"NWS data at {sum(map(bool, nws))} of {len(nws)} points (the rest use models only)")
    frames = [process(r, models, hours, n) for r, n in zip(raw, nws)]
    city_frames = frames[len(grid_pts):]
    # safety net: never let the map stop before the storm does in the blended forecast
    needed = min(SPAN, storm_hours(city_frames))
    if needed > choice["hours"]:
        print(f"map extended from {choice['hours']} to {needed} h to cover the storm")
        choice["hours"] = needed
    note = {"headline": "Automated model blend", "discussion": "Forecaster review unavailable for this run.",
            "confidence": "low"}
    adjustments = []
    if not is_mock:
        try:
            note = review({n: city_values(f[:choice["hours"] // STEP]) for n, f in zip(CITIES, city_frames)}, observations(), choice)
            adjustments = note.get("adjustments", [])
            adjust(points, frames, adjustments)
        except Exception as e:
            print("review failed:", e)
    data = {"issued": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
            "start": raw[0]["hourly"]["time"][0] + "Z", "step": STEP, "lats": LATS, "lons": LONS,
            "plan": choice, "nws_share": round(sum(map(bool, nws)) / len(nws), 2), "grid": frames[:len(grid_pts)],
            "cities": [{"name": n, "lat": CITIES[n][0], "lon": CITIES[n][1], **city_values(f), "f": f}
                       for n, f in zip(CITIES, city_frames)],
            **{k: note.get(k, "") for k in ("headline", "discussion", "confidence")}}
    text = json.dumps(data, separators=(",", ":"))
    (SITE / "data.json").write_text(text)
    if not is_mock:
        (SITE / "archive" / f"{data['issued'][:13]}.json").write_text(text)

if __name__ == "__main__":
    main()