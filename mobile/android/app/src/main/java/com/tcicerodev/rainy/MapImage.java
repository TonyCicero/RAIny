package com.tcicerodev.rainy;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Typeface;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONException;

/** Draws the forecast map for the widget, in the style of the map on the home page. */
final class MapImage {

    private static final double WEST = -83, NORTH = 42.75, WIDE = 10, TALL = 6.5;
    private static final int W = 720; // Android limits how much picture data a widget may send
    private static final int H = (int) Math.round(W * TALL / (WIDE * .773));
    private static final int HEADER = 60; // the widget's height that the map cannot use, in dp

    private MapImage() {}

    private static float x(double lon) {
        return (float) ((lon - WEST) / WIDE * W);
    }

    private static float y(double lat) {
        return (float) ((NORTH - lat) / TALL * H);
    }

    private static Path states(Context c) throws IOException, JSONException {
        ByteArrayOutputStream text = new ByteArrayOutputStream();
        try (InputStream in = c.getAssets().open("public/states.json")) { // the copy the app's pages use
            byte[] part = new byte[16384];
            for (int n; (n = in.read(part)) > 0;) text.write(part, 0, n);
        }
        JSONArray rings = new JSONArray(new String(text.toByteArray(), StandardCharsets.UTF_8));
        Path path = new Path();
        for (int r = 0; r < rings.length(); r++) {
            JSONArray ring = rings.getJSONArray(r);
            for (int i = 0; i < ring.length(); i++) {
                float px = x(ring.getJSONArray(i).getDouble(0)), py = y(ring.getJSONArray(i).getDouble(1));
                if (i == 0) path.moveTo(px, py);
                else path.lineTo(px, py);
            }
            path.close();
        }
        return path;
    }

    /** width and height are the widget's size in dp, or 0 if unknown. */
    static Bitmap draw(Context c, Forecast forecast, String layer, long time, double lat, double lon, int width, int height)
        throws IOException, JSONException {
        // k is one dp in the finished picture, so text stays readable at every widget size
        double shown = width > 0 ? width - 24 : 300;
        if (height > HEADER) shown = Math.min(shown, (height - HEADER) * (double) W / H);
        float k = (float) (W / Math.max(160, shown));

        Bitmap image = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(image);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        Path states = states(c);
        paint.setColor(0xFF121826);
        canvas.drawPath(states, paint);

        int sw = W / 5, sh = H / 5;
        Bitmap shade = Bitmap.createBitmap(forecast.shading(layer, time, sw, sh, WEST, NORTH, WIDE, TALL), sw, sh,
            Bitmap.Config.ARGB_8888);
        canvas.save();
        canvas.clipPath(states);
        paint.setColor(0xFF000000);
        paint.setAlpha(153);
        canvas.drawBitmap(shade, null, new Rect(0, 0, W, H), paint);
        canvas.restore();

        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeJoin(Paint.Join.ROUND);
        paint.setStrokeWidth(k);
        paint.setColor(0xFF2A364F);
        canvas.drawPath(states, paint);

        paint.setTypeface(Typeface.MONOSPACE);
        paint.setTextSize(10 * k);
        List<RectF> used = new ArrayList<>();
        for (Forecast.City city : forecast.cities(layer, time)) {
            String name = city.name.toUpperCase(Locale.US);
            float a = x(city.lon), b = y(city.lat);
            float wide = Math.max(paint.measureText(name), paint.measureText(city.label));
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(0xFFE2E8F0);
            canvas.drawCircle(a, b, 2.5f * k, paint);
            for (float left : new float[] { a + 5 * k, a - 5 * k - wide }) {
                RectF box = new RectF(left, b - 10 * k, left + wide, b + 12 * k);
                if (left < 0 || box.right > W || hits(used, box)) continue;
                used.add(box);
                text(canvas, paint, name, left, b - 2 * k, 0xFF94A3B8, k);
                text(canvas, paint, city.label, left, b + 9 * k, 0xFFFFFFFF, k);
                break;
            }
        }

        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(2 * k);
        paint.setColor(0xFF00E5FF);
        canvas.drawCircle(x(lon), y(lat), 7 * k, paint); // the chosen place
        return image;
    }

    private static boolean hits(List<RectF> used, RectF box) {
        for (RectF u : used) if (RectF.intersects(u, box)) return true;
        return false;
    }

    private static void text(Canvas canvas, Paint paint, String text, float x, float y, int colour, float k) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(3 * k);
        paint.setColor(0xFF121826);
        canvas.drawText(text, x, y, paint);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(colour);
        canvas.drawText(text, x, y, paint);
    }
}
