package com.tcicerodev.rainy;

import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.widget.RemoteViews;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import org.json.JSONException;
import org.json.JSONObject;

/** Fetches, stores and draws what the widgets show. */
final class Widgets {

    private static final String TAG = "RAInyWidgets";
    private static final String FORECAST = "https://tonycicero.github.io/RAIny/data.json";
    private static final String NWS = "https://api.weather.gov/";
    private static final int JOB = 1;
    private static final long OLD = 2 * 3600000L; // stations report about once an hour

    private static final String[] LAYERS = { Forecast.PRECIP, Forecast.GUST, Forecast.TEMP };
    private static final int[] TITLES = { R.string.map_precip, R.string.map_gust, R.string.map_temp };

    private static final Object FETCHING = new Object(), DRAWING = new Object();

    private Widgets() {}

    private static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("widgets", Context.MODE_PRIVATE);
    }

    // ---- The chosen place ----

    /** Text, because preferences cannot hold a double and the forecast cities are found by exact coordinates. */
    private static class Place {
        final String name, key;
        final double lat, lon;

        Place(Context c) {
            SharedPreferences p = prefs(c);
            name = p.getString("name", "Washington"); // the app's own default
            String la = p.getString("lat", "38.9"), lo = p.getString("lon", "-77.04");
            lat = Double.parseDouble(la);
            lon = Double.parseDouble(lo);
            key = la + "," + lo;
        }
    }

    /** Returns whether the place changed. */
    static boolean setPlace(Context c, String name, double lat, double lon) {
        Place old = new Place(c);
        if (old.name.equals(name) && old.lat == lat && old.lon == lon) return false;
        prefs(c).edit().putString("name", name).putString("lat", Double.toString(lat))
            .putString("lon", Double.toString(lon)).commit();
        return true;
    }

    // ---- Map types, one per map widget ----

    private static int layer(Context c, int id) {
        return Math.floorMod(prefs(c).getInt("layer." + id, 0), LAYERS.length);
    }

    static void nextLayer(Context c, int id) {
        prefs(c).edit().putInt("layer." + id, (layer(c, id) + 1) % LAYERS.length).commit();
    }

    static void forget(Context c, int id) {
        prefs(c).edit().remove("layer." + id).apply();
    }

    // ---- Fetching ----

    private static int[] ids(Context c, Class<? extends BaseWidget> type) {
        return AppWidgetManager.getInstance(c).getAppWidgetIds(new ComponentName(c, type));
    }

    private static boolean none(Context c) {
        return ids(c, NowWidget.class).length + ids(c, WeekWidget.class).length + ids(c, MapWidget.class).length == 0;
    }

    /** Fetch soon. The short wait merges the requests when several widgets ask at the same time. */
    static void schedule(Context c) {
        if (none(c)) return;
        JobInfo job = new JobInfo.Builder(JOB, new ComponentName(c, WidgetJob.class))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setMinimumLatency(1000)
            .build();
        c.getSystemService(JobScheduler.class).schedule(job);
    }

    /** Returns false when the forecast could not be fetched, so the job is tried again. */
    static boolean fetch(Context c) {
        synchronized (FETCHING) {
            if (none(c)) return true;
            boolean done = true;
            try {
                fetchForecast(c);
            } catch (IOException | JSONException | RuntimeException e) {
                Log.w(TAG, "forecast", e);
                done = false;
            }
            try {
                if (ids(c, NowWidget.class).length > 0) fetchCurrent(c);
            } catch (IOException | JSONException | RuntimeException e) {
                Log.w(TAG, "current weather", e); // the widget shows the forecast for this hour instead
            }
            return done;
        }
    }

    private static File file(Context c) {
        return new File(c.getFilesDir(), "forecast.json");
    }

    private static void fetchForecast(Context c) throws IOException, JSONException {
        File file = file(c);
        HttpURLConnection http = open(FORECAST);
        String tag = prefs(c).getString("etag", null);
        if (tag != null && file.exists()) http.setRequestProperty("If-None-Match", tag);
        try {
            int code = http.getResponseCode();
            if (code == HttpURLConnection.HTTP_NOT_MODIFIED) return;
            if (code != HttpURLConnection.HTTP_OK) throw new IOException("status " + code);
            byte[] body = read(http.getInputStream());
            new Forecast(new JSONObject(new String(body, StandardCharsets.UTF_8))); // keep the old one if this is broken
            File fresh = new File(c.getFilesDir(), "forecast.new");
            try (FileOutputStream out = new FileOutputStream(fresh)) {
                out.write(body);
            }
            if (!fresh.renameTo(file)) throw new IOException("could not save the forecast");
            prefs(c).edit().putString("etag", http.getHeaderField("ETag")).commit();
        } finally {
            http.disconnect();
        }
    }

    /** The nearest station's latest report, as on the home page. */
    private static void fetchCurrent(Context c) throws IOException, JSONException {
        Place place = new Place(c);
        SharedPreferences p = prefs(c);
        String station = p.getString("station", null);
        if (station == null || !place.key.equals(p.getString("station.for", null))) {
            JSONObject point = get(NWS + String.format(Locale.US, "points/%.4f,%.4f", place.lat, place.lon));
            station = get(point.getJSONObject("properties").getString("observationStations"))
                .getJSONArray("features").getJSONObject(0).getJSONObject("properties").getString("stationIdentifier");
            p.edit().putString("station", station).putString("station.for", place.key).commit();
        }
        JSONObject report = get(NWS + "stations/" + station + "/observations/latest").getJSONObject("properties");
        JSONObject now = new JSONObject().put("for", place.key).put("time", report.getString("timestamp"))
            .put("text", report.optString("textDescription"));
        JSONObject temp = report.optJSONObject("temperature");
        if (temp != null && !temp.isNull("value")) now.put("temp", temp.getDouble("value") * 9 / 5 + 32);
        p.edit().putString("current", now.toString()).commit();
    }

    private static HttpURLConnection open(String url) throws IOException {
        HttpURLConnection http = (HttpURLConnection) new URL(url).openConnection();
        http.setConnectTimeout(15000);
        http.setReadTimeout(30000);
        http.setRequestProperty("User-Agent", "RAIny-Android-widget"); // NWS refuses requests without one
        return http;
    }

    private static JSONObject get(String url) throws IOException, JSONException {
        HttpURLConnection http = open(url);
        try {
            if (http.getResponseCode() != HttpURLConnection.HTTP_OK) throw new IOException("status " + http.getResponseCode());
            return new JSONObject(new String(read(http.getInputStream()), StandardCharsets.UTF_8));
        } finally {
            http.disconnect();
        }
    }

    private static byte[] read(InputStream in) throws IOException {
        try (InputStream from = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] part = new byte[16384];
            for (int n; (n = from.read(part)) > 0;) out.write(part, 0, n);
            return out.toByteArray();
        }
    }

    // ---- Drawing ----

    /** Draw every widget from what is stored. */
    static void draw(Context c) {
        synchronized (DRAWING) {
            if (none(c)) return;
            Forecast forecast = null;
            try {
                if (file(c).exists()) {
                    byte[] body = read(new FileInputStream(file(c)));
                    forecast = new Forecast(new JSONObject(new String(body, StandardCharsets.UTF_8)));
                }
            } catch (IOException | JSONException | RuntimeException e) {
                Log.w(TAG, "stored forecast", e);
            }
            Place place = new Place(c);
            long time = System.currentTimeMillis();
            AppWidgetManager manager = AppWidgetManager.getInstance(c);
            for (int id : ids(c, NowWidget.class)) {
                try {
                    manager.updateAppWidget(id, now(c, forecast, place, time));
                } catch (JSONException | RuntimeException e) {
                    Log.w(TAG, "current weather widget", e);
                }
            }
            for (int id : ids(c, WeekWidget.class)) {
                try {
                    manager.updateAppWidget(id, week(c, forecast, place, time));
                } catch (JSONException | RuntimeException e) {
                    Log.w(TAG, "7-day widget", e);
                }
            }
            for (int id : ids(c, MapWidget.class)) {
                try {
                    manager.updateAppWidget(id, map(c, forecast, place, time, id, manager.getAppWidgetOptions(id)));
                } catch (IOException | JSONException | RuntimeException e) {
                    Log.w(TAG, "map widget", e);
                }
            }
        }
    }

    /** A layout that opens the app when tapped. */
    private static RemoteViews views(Context c, int layout) {
        RemoteViews v = new RemoteViews(c.getPackageName(), layout);
        Intent open = new Intent(c, MainActivity.class).setAction(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        v.setOnClickPendingIntent(android.R.id.background, PendingIntent.getActivity(c, 0, open,
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
        return v;
    }

    private static RemoteViews now(Context c, Forecast forecast, Place place, long time) throws JSONException {
        RemoteViews v = views(c, R.layout.widget_now);
        v.setTextViewText(R.id.place, place.name);

        String icon = null, text = "", source = "";
        double temp = 0;
        JSONObject report = new JSONObject(prefs(c).getString("current", "{}"));
        if (place.key.equals(report.optString("for")) && report.has("temp")) {
            try {
                long at = Forecast.parse(report.getString("time"), "yyyy-MM-dd'T'HH:mm:ssXXX");
                if (time - at < OLD) {
                    temp = report.getDouble("temp");
                    text = report.optString("text");
                    icon = Forecast.icon(text);
                    source = c.getString(R.string.observed, Forecast.eastern(at, "h:mm a"));
                }
            } catch (java.text.ParseException e) {
                Log.w(TAG, "report time", e);
            }
        }
        // no recent report: use the forecast for this hour, and say so
        Forecast.Hour hour = icon == null && forecast != null ? forecast.hour(place.lat, place.lon, time) : null;
        if (hour != null) {
            temp = hour.temp;
            icon = hour.icon;
            text = c.getString(name(icon));
            source = c.getString(R.string.forecast_hour, Forecast.eastern(time, "h a"));
        }
        boolean any = icon != null;
        if (Forecast.SUN.equals(icon) && Forecast.night(place.lat, place.lon, time)) icon = Forecast.MOON;

        v.setTextViewText(R.id.temp, any ? Math.round(temp) + "°" : "–");
        v.setTextViewText(R.id.text, any ? text : c.getString(forecast == null ? R.string.waiting : R.string.expired));
        v.setViewVisibility(R.id.icon, any ? View.VISIBLE : View.GONE);
        if (any) v.setImageViewResource(R.id.icon, icon(icon));
        v.setTextViewText(R.id.source, source);

        List<Forecast.Day> days = forecast == null ? null : forecast.days(place.lat, place.lon, time);
        boolean range = days != null && !days.isEmpty();
        v.setViewVisibility(R.id.range, range ? View.VISIBLE : View.GONE);
        if (range) {
            Forecast.Day d = days.get(0);
            v.setTextViewText(R.id.range, c.getString(R.string.range, Math.round(d.high), Math.round(d.low)));
        }
        return v;
    }

    private static RemoteViews week(Context c, Forecast forecast, Place place, long time) throws JSONException {
        RemoteViews v = views(c, R.layout.widget_week);
        v.setTextViewText(R.id.place, place.name);
        v.removeAllViews(R.id.days);
        List<Forecast.Day> days = forecast == null ? null : forecast.days(place.lat, place.lon, time);
        boolean any = days != null && !days.isEmpty();
        v.setViewVisibility(R.id.days, any ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.message, any ? View.GONE : View.VISIBLE);
        v.setTextViewText(R.id.source, any ? c.getString(R.string.issued, forecast.issued()) : "");
        if (!any) {
            v.setTextViewText(R.id.message, c.getString(forecast == null ? R.string.waiting : R.string.expired));
            return v;
        }
        for (Forecast.Day d : days) {
            RemoteViews day = new RemoteViews(c.getPackageName(), R.layout.widget_day);
            String amount = Forecast.amount(d), sky = c.getString(name(d.icon));
            day.setTextViewText(R.id.day, d.name);
            day.setImageViewResource(R.id.icon, icon(d.icon));
            day.setContentDescription(R.id.icon, sky);
            day.setTextViewText(R.id.high, Math.round(d.high) + "°");
            day.setTextViewText(R.id.low, Math.round(d.low) + "°");
            day.setTextViewText(R.id.amount, amount);
            v.addView(R.id.days, day);
        }
        return v;
    }

    private static RemoteViews map(Context c, Forecast forecast, Place place, long time, int id, Bundle size)
        throws IOException, JSONException {
        RemoteViews v = views(c, R.layout.widget_map);
        int layer = layer(c, id);
        v.setTextViewText(R.id.title, c.getString(TITLES[layer]));
        Intent next = new Intent(c, MapWidget.class).setAction(MapWidget.NEXT_MAP)
            .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id);
        v.setOnClickPendingIntent(R.id.next, PendingIntent.getBroadcast(c, id, next,
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));

        boolean any = forecast != null && !forecast.expired(time);
        v.setViewVisibility(R.id.map, any ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.message, any ? View.GONE : View.VISIBLE);
        if (!any) {
            v.setTextViewText(R.id.message, c.getString(forecast == null ? R.string.waiting : R.string.expired));
            return v;
        }
        int width = size.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 0);
        int height = size.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0);
        v.setImageViewBitmap(R.id.map, MapImage.draw(c, forecast, LAYERS[layer], time, place.lat, place.lon, width, height));
        v.setContentDescription(R.id.map, c.getString(TITLES[layer]));
        return v;
    }

    private static int icon(String icon) {
        switch (icon) {
            case Forecast.SNOW: return R.drawable.w_snow;
            case Forecast.ICE: return R.drawable.w_ice;
            case Forecast.RAIN: return R.drawable.w_rain;
            case Forecast.CLOUD: return R.drawable.w_cloud;
            case Forecast.MOON: return R.drawable.w_moon;
            default: return R.drawable.w_sun;
        }
    }

    private static int name(String icon) {
        switch (icon) {
            case Forecast.SNOW: return R.string.snow;
            case Forecast.ICE: return R.string.ice;
            case Forecast.RAIN: return R.string.rain;
            case Forecast.CLOUD: return R.string.cloudy;
            default: return R.string.clear;
        }
    }
}
