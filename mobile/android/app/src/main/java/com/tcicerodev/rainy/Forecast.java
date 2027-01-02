package com.tcicerodev.rainy;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.text.ParseException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Reads data.json for the widgets. The numbers must match the home page, so keep this in step with around, hourly,
 * forecast, icon, kind and the colour scales in site/index.html. No Android classes here, so it can be unit tested.
 */
class Forecast {

    static final String SNOW = "snow", ICE = "ice", RAIN = "rain", CLOUD = "cloud", SUN = "sun", MOON = "moon";
    static final String PRECIP = "precip", GUST = "gust", TEMP = "temp";
    static final TimeZone EASTERN = TimeZone.getTimeZone("America/New_York");

    private static final long HOUR = 3600000L;
    private static final int DAY_HOURS = 24;

    /** One day in the 7-day forecast. */
    static class Day {
        String name;
        String icon;
        double high = -999, low = 999, gust, snow, ice, rain;
    }

    /** Conditions in one hour. */
    static class Hour {
        double temp, gust;
        String icon;
    }

    /** A forecast city on the map. */
    static class City {
        String name, label;
        double lat, lon;
    }

    /** What falls or blows at one spot during the next 24 hours. */
    static class Next {
        double snow, ice, rain, gust = 0, high = -999;
    }

    private final JSONObject data;
    private final JSONArray lats, lons, grid, cities;
    private final long start;
    private final int step, size;

    Forecast(JSONObject data) throws JSONException {
        this.data = data;
        lats = data.getJSONArray("lats");
        lons = data.getJSONArray("lons");
        grid = data.getJSONArray("grid");
        cities = data.getJSONArray("cities");
        step = data.getInt("step");
        size = grid.getJSONArray(0).length();
        try {
            start = parse(data.getString("start"), "yyyy-MM-dd'T'HH:mmXXX");
        } catch (ParseException e) {
            throw new JSONException("start: " + e.getMessage());
        }
    }

    static long parse(String text, String pattern) throws ParseException {
        return new SimpleDateFormat(pattern, Locale.US).parse(text).getTime();
    }

    static String eastern(long time, String pattern) {
        SimpleDateFormat f = new SimpleDateFormat(pattern, Locale.US);
        f.setTimeZone(EASTERN);
        return f.format(new Date(time));
    }

    static String number(double v, int digits) {
        return new BigDecimal(v).setScale(digits, RoundingMode.HALF_UP).toPlainString();
    }

    /** The 3-hour step that covers this time. */
    private int frame(long time) {
        return (int) Math.max(0, Math.floorDiv(time - start, step * HOUR));
    }

    boolean expired(long time) {
        return frame(time) >= size;
    }

    String issued() {
        try {
            return eastern(parse(data.getString("issued"), "yyyy-MM-dd'T'HH:mmXXX"), "EEE h:mm a");
        } catch (JSONException | ParseException e) {
            return "";
        }
    }

    // ---- One place ----

    private JSONObject city(double lat, double lon) throws JSONException {
        for (int i = 0; i < cities.length(); i++) {
            JSONObject c = cities.getJSONObject(i);
            if (c.getDouble("lat") == lat && c.getDouble("lon") == lon) return c;
        }
        return null;
    }

    /** The four grid points around a spot: { index, weight }. */
    private double[][] around(double lat, double lon) throws JSONException {
        int nx = lons.length(), ny = lats.length();
        double fx = clamp((lon - lons.getDouble(0)) / .5, nx - 1);
        double fy = clamp((lat - lats.getDouble(0)) / .5, ny - 1);
        int i = Math.min((int) fx, nx - 2), j = Math.min((int) fy, ny - 2);
        double a = fx - i, b = fy - j;
        return new double[][] {
            { j * nx + i, (1 - a) * (1 - b) },
            { j * nx + i + 1, a * (1 - b) },
            { (j + 1) * nx + i, (1 - a) * b },
            { (j + 1) * nx + i + 1, a * b }
        };
    }

    private static double clamp(double v, double max) {
        return Math.max(0, Math.min(max, v));
    }

    /** Every step for a place. Forecast cities have their own numbers; anywhere else is read from the grid. */
    private List<Map<String, Double>> series(double lat, double lon) throws JSONException {
        JSONObject city = city(lat, lon);
        if (city != null) return steps(city.getJSONArray("f"));
        List<Map<String, Double>> out = new ArrayList<>();
        for (double[] part : around(lat, lon)) {
            List<Map<String, Double>> steps = steps(grid.getJSONArray((int) part[0]));
            for (int f = 0; f < size; f++) {
                if (out.size() <= f) out.add(new LinkedHashMap<>());
                for (Map.Entry<String, Double> e : steps.get(f).entrySet()) {
                    Double sum = out.get(f).get(e.getKey());
                    out.get(f).put(e.getKey(), (sum == null ? 0 : sum) + e.getValue() * part[1]);
                }
            }
        }
        return out;
    }

    private static List<Map<String, Double>> steps(JSONArray frames) throws JSONException {
        List<Map<String, Double>> out = new ArrayList<>();
        for (int f = 0; f < frames.length(); f++) {
            JSONObject g = frames.getJSONObject(f);
            Map<String, Double> o = new LinkedHashMap<>();
            for (String k : new String[] { SNOW, ICE, RAIN, GUST, TEMP, "sky" }) o.put(k, g.getDouble(k));
            // forecasts from before hourly highs and lows were kept only have the average
            o.put("hi", g.optDouble("hi", g.getDouble(TEMP)));
            o.put("lo", g.optDouble("lo", g.getDouble(TEMP)));
            out.add(o);
        }
        return out;
    }

    /** Amount that falls during one step. The steps hold running totals. */
    private static double fell(List<Map<String, Double>> s, int f, String k) {
        return s.get(f).get(k) - (f > 0 ? s.get(f - 1).get(k) : 0);
    }

    /** Up to 7 days, starting with what is left of today. */
    List<Day> days(double lat, double lon, long time) throws JSONException {
        List<Map<String, Double>> s = series(lat, lon);
        Map<String, Day> days = new LinkedHashMap<>();
        Map<String, double[]> skies = new LinkedHashMap<>();
        for (int f = frame(time); f < size; f++) {
            long at = start + f * step * HOUR;
            String key = eastern(at, "yyyy-MM-dd");
            Day d = days.get(key);
            if (d == null) {
                if (days.size() == 7) break;
                days.put(key, d = new Day());
                skies.put(key, new double[2]);
                d.name = eastern(at, "EEE");
            }
            Map<String, Double> g = s.get(f);
            d.high = Math.max(d.high, g.get("hi"));
            d.low = Math.min(d.low, g.get("lo"));
            d.gust = Math.max(d.gust, g.get(GUST));
            d.snow += fell(s, f, SNOW);
            d.ice += fell(s, f, ICE);
            d.rain += fell(s, f, RAIN);
            skies.get(key)[0] += g.get("sky");
            skies.get(key)[1]++;
        }
        for (Map.Entry<String, Day> e : days.entrySet()) {
            Day d = e.getValue();
            double[] sky = skies.get(e.getKey());
            d.icon = icon(d.snow, d.ice, d.rain, sky[0] / sky[1]);
        }
        return new ArrayList<>(days.values());
    }

    /** The forecast for this hour, or null when the forecast is over. */
    Hour hour(double lat, double lon, long time) throws JSONException {
        if (expired(time)) return null;
        int i = (int) Math.max(0, Math.floorDiv(time - start, HOUR));
        Hour h = new Hour();
        JSONObject city = city(lat, lon);
        JSONArray hourly = data.optJSONArray("grid_hourly");
        double[][] parts = null;
        if (city != null && city.has("h")) parts = new double[][] { { -1, 1 } };
        else if (city == null && hourly != null) parts = around(lat, lon);

        if (parts != null) {
            double snow = 0, ice = 0, rain = 0, sky = 0;
            boolean covered = true;
            for (double[] part : parts) {
                JSONObject o = part[0] < 0 ? city.getJSONObject("h") : hourly.getJSONObject((int) part[0]);
                covered &= i < o.getJSONArray(TEMP).length();
                h.temp += value(o, TEMP, i) * part[1];
                h.gust += value(o, GUST, i) * part[1];
                sky += value(o, "sky", i) * part[1];
                snow += value(o, SNOW, i) * part[1];
                ice += value(o, ICE, i) * part[1];
                rain += value(o, RAIN, i) * part[1];
            }
            if (covered) {
                h.icon = icon(snow * 3, ice * 3, rain * 3, sky); // the icon limits are for 3 hours
                return h;
            }
        }
        List<Map<String, Double>> s = series(lat, lon);
        int f = frame(time);
        h.temp = s.get(f).get(TEMP);
        h.gust = s.get(f).get(GUST);
        h.icon = icon(fell(s, f, SNOW), fell(s, f, ICE), fell(s, f, RAIN), s.get(f).get("sky"));
        return h;
    }

    /** Amounts that are zero throughout are left out of the hourly lists. */
    private static double value(JSONObject o, String k, int i) {
        JSONArray list = o.optJSONArray(k);
        return list == null ? 0 : list.optDouble(i, 0);
    }

    static String icon(double snow, double ice, double rain, double sky) {
        return ice >= .01 ? ICE : snow >= .1 ? SNOW : rain >= .02 ? RAIN : sky > 60 ? CLOUD : SUN;
    }

    /** The icon for a weather station's description, such as "Light Rain and Fog". */
    static String icon(String text) {
        String t = text.toLowerCase(Locale.US);
        if (has(t, "freezing rain", "freezing drizzle", "ice", "sleet", "hail", "wintry")) return ICE;
        if (has(t, "snow", "flurr")) return SNOW;
        if (has(t, "rain", "drizzle", "shower", "thunder", "storm")) return RAIN;
        if (has(t, "mostly clear", "mostly sunny", "clear", "fair", "sunny", "few clouds")) return SUN;
        return CLOUD;
    }

    private static boolean has(String text, String... words) {
        for (String w : words) if (text.contains(w)) return true;
        return false;
    }

    /** Whether the sun is down, to within about 15 minutes. */
    static boolean night(double lat, double lon, long time) {
        double days = time / 86400000.0; // since Jan 1, 1970
        double tilt = Math.toRadians(-23.44) * Math.cos(2 * Math.PI * (days % 365.25 + 10) / 365.25);
        double angle = Math.toRadians(15 * (days % 1 * 24 + lon / 15 - 12));
        double phi = Math.toRadians(lat);
        return Math.sin(phi) * Math.sin(tilt) + Math.cos(phi) * Math.cos(tilt) * Math.cos(angle) < -.0145;
    }

    /** The main kind of precipitation as an amount, or an empty string. */
    static String amount(Day d) {
        if (d.ice >= .01) return number(d.ice, 2) + "″";
        if (d.snow >= .1) return number(d.snow, 1) + "″";
        return d.rain >= .01 ? number(d.rain, 2) + "″" : "";
    }

    // ---- The map: totals and peaks for the next 24 hours ----

    private Next next(JSONArray frames, int from) throws JSONException {
        int to = Math.min(size, from + DAY_HOURS / step) - 1;
        Next n = new Next();
        JSONObject last = frames.getJSONObject(to);
        JSONObject before = from > 0 ? frames.getJSONObject(from - 1) : new JSONObject();
        n.snow = last.getDouble(SNOW) - before.optDouble(SNOW, 0);
        n.ice = last.getDouble(ICE) - before.optDouble(ICE, 0);
        n.rain = last.getDouble(RAIN) - before.optDouble(RAIN, 0);
        for (int f = from; f <= to; f++) {
            JSONObject g = frames.getJSONObject(f);
            n.gust = Math.max(n.gust, g.getDouble(GUST));
            n.high = Math.max(n.high, g.optDouble("hi", g.getDouble(TEMP)));
        }
        return n;
    }

    /** Cities with their map labels. Empty when the forecast is over. */
    List<City> cities(String layer, long time) throws JSONException {
        List<City> out = new ArrayList<>();
        if (expired(time)) return out;
        for (int i = 0; i < cities.length(); i++) {
            JSONObject c = cities.getJSONObject(i);
            City city = new City();
            city.name = c.getString("name");
            city.lat = c.getDouble("lat");
            city.lon = c.getDouble("lon");
            city.label = label(next(c.getJSONArray("f"), frame(time)), layer);
            out.add(city);
        }
        return out;
    }

    static String label(Next n, String layer) {
        if (layer.equals(GUST)) return Math.round(n.gust) + " mph";
        if (layer.equals(TEMP)) return Math.round(n.high) + "°F";
        StringBuilder s = new StringBuilder();
        if (n.snow >= .1) s.append("S ").append(number(n.snow, 1)).append("″ ");
        if (n.ice >= .01) s.append("I ").append(number(n.ice, 2)).append("″ ");
        if (n.rain >= .01) s.append("R ").append(number(n.rain, 2)).append("″");
        return s.length() == 0 ? "0″" : s.toString().trim();
    }

    /** Map colours, row by row from the top left corner. Clear (0) where there is nothing to show. */
    int[] shading(String layer, long time, int width, int height, double west, double north, double wide, double tall)
        throws JSONException {
        int[] out = new int[width * height];
        if (expired(time)) return out;
        Next[] points = new Next[grid.length()];
        for (int i = 0; i < points.length; i++) points[i] = next(grid.getJSONArray(i), frame(time));
        for (int y = 0; y < height; y++) {
            for (int x = 0; x < width; x++) {
                double lon = west + (x + .5) / width * wide, lat = north - (y + .5) / height * tall;
                Next n = new Next();
                n.high = 0;
                for (double[] part : around(lat, lon)) {
                    Next p = points[(int) part[0]];
                    n.snow += p.snow * part[1];
                    n.ice += p.ice * part[1];
                    n.rain += p.rain * part[1];
                    n.gust += p.gust * part[1];
                    n.high += p.high * part[1];
                }
                out[y * width + x] = colour(n, layer);
            }
        }
        return out;
    }

    private static final double[] SNOW_AT = { .1, 1, 3, 6, 10 }, ICE_AT = { .01, .1, .25, .5, .75 },
        RAIN_AT = { .1, .5, 1, 2, 3 }, GUST_AT = { 20, 35, 45, 55, 65 }, TEMP_AT = { 0, 25, 45, 65, 85, 100 };
    private static final int[] SNOW_C = { 0xDBEAFE, 0x93C5FD, 0x60A5FA, 0x3B82F6, 0x1D4ED8 },
        ICE_C = { 0xFCE7F3, 0xF9A8D4, 0xF472B6, 0xEC4899, 0xBE185D },
        RAIN_C = { 0xDCFCE7, 0x86EFAC, 0x4ADE80, 0x22C55E, 0x15803D },
        GUST_C = { 0x0E7490, 0x00E5FF, 0x2979FF, 0xD500F9, 0xFF1744 },
        TEMP_C = { 0x6366F1, 0x38BDF8, 0x10B981, 0xFACC15, 0xF97316, 0xEF4444 };

    static int colour(Next n, String layer) {
        if (layer.equals(TEMP)) return shade(TEMP_AT, TEMP_C, n.high);
        if (layer.equals(GUST)) return n.gust < 20 ? 0 : shade(GUST_AT, GUST_C, n.gust);
        if (n.ice >= .05) return shade(ICE_AT, ICE_C, n.ice);
        if (n.snow >= .1 && (n.snow >= 1 || n.snow / 10 >= n.rain)) return shade(SNOW_AT, SNOW_C, n.snow);
        if (n.rain >= .1) return shade(RAIN_AT, RAIN_C, n.rain);
        if (n.snow >= .1) return shade(SNOW_AT, SNOW_C, n.snow);
        return n.ice >= .01 ? shade(ICE_AT, ICE_C, n.ice) : 0;
    }

    private static int shade(double[] at, int[] colours, double v) {
        int i = 1;
        while (i < at.length - 1 && v > at[i]) i++;
        double f = clamp((v - at[i - 1]) / (at[i] - at[i - 1]), 1);
        int out = 0xFF;
        for (int bits = 16; bits >= 0; bits -= 8) {
            int a = colours[i - 1] >> bits & 255, b = colours[i] >> bits & 255;
            out = out << 8 | (int) Math.round(a + (b - a) * f);
        }
        return out;
    }
}
