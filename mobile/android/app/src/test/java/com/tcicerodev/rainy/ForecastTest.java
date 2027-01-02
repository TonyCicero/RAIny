package com.tcicerodev.rainy;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

public class ForecastTest {

    private static final long HOUR = 3600000L;
    private static final long START = 1799020800000L; // Mon Jan 4, 2027, 00:00 UTC = Sun 7 PM Eastern

    /** A 2 x 2 grid and one city. Point n is n * 10 degrees warmer. It snows 1 inch in each of the steps 8 to 11. */
    private static JSONObject data(boolean hourly) throws Exception {
        JSONArray grid = new JSONArray(), gridHourly = new JSONArray();
        for (int n = 0; n < 4; n++) {
            grid.put(frames(20 + n * 10));
            gridHourly.put(hours(20 + n * 10));
        }
        JSONObject city = new JSONObject().put("name", "Town").put("lat", 39.1).put("lon", -77.1).put("f", frames(50));
        JSONObject d = new JSONObject().put("start", "2027-01-04T00:00Z").put("issued", "2027-01-04T01:05+00:00")
            .put("step", 3).put("lats", new JSONArray("[39,39.5]")).put("lons", new JSONArray("[-77.5,-77]"))
            .put("grid", grid).put("cities", new JSONArray().put(city));
        if (hourly) {
            city.put("h", hours(50));
            d.put("grid_hourly", gridHourly);
        }
        return d;
    }

    private static JSONArray frames(int temp) throws Exception {
        JSONArray out = new JSONArray();
        for (int f = 0; f < 56; f++) {
            out.put(new JSONObject().put("snow", Math.max(0, Math.min(4, f - 7))).put("ice", 0).put("rain", 0)
                .put("gust", f).put("temp", temp).put("hi", temp + 3).put("lo", temp - 2).put("sky", 10));
        }
        return out;
    }

    private static JSONObject hours(int temp) throws Exception {
        JSONArray t = new JSONArray(), g = new JSONArray(), s = new JSONArray();
        for (int i = 0; i < 47; i++) {
            t.put(temp + i);
            g.put(5);
            s.put(80);
        }
        return new JSONObject().put("temp", t).put("gust", g).put("sky", s);
    }

    @Test
    public void groupsDaysInEasternTime() throws Exception {
        List<Forecast.Day> days = new Forecast(data(false)).days(39.1, -77.1, START + HOUR);
        assertEquals(7, days.size());
        assertEquals("Sun", days.get(0).name);
        assertEquals("Mon", days.get(1).name);
        assertEquals(53, days.get(0).high, 0);
        assertEquals(48, days.get(0).low, 0);
        // steps 8 and 9 start at 7 PM and 10 PM Monday; the rest of the snow falls on Tuesday
        assertEquals(2, days.get(1).snow, 1e-9);
        assertEquals(Forecast.SNOW, days.get(1).icon);
        assertEquals("2.0″", Forecast.amount(days.get(1)));
        assertEquals(2, days.get(2).snow, 1e-9);
        assertEquals("", Forecast.amount(days.get(0)));
    }

    @Test
    public void readsPlacesBetweenGridPoints() throws Exception {
        Forecast f = new Forecast(data(true));
        assertEquals(35, f.hour(39.25, -77.25, START).temp, 1e-9); // the middle of 20, 30, 40 and 50
        assertEquals(38, f.days(39.25, -77.25, START).get(0).high, 1e-9);
    }

    @Test
    public void usesHourlyNumbersThenSteps() throws Exception {
        Forecast f = new Forecast(data(true));
        assertEquals(52, f.hour(39.1, -77.1, START + 2 * HOUR + 1).temp, 0);
        assertEquals(Forecast.CLOUD, f.hour(39.1, -77.1, START).icon);
        assertEquals(50, f.hour(39.1, -77.1, START + 47 * HOUR).temp, 0); // past the hourly numbers
        assertEquals(50, new Forecast(data(false)).hour(39.1, -77.1, START + 2 * HOUR).temp, 0);
    }

    @Test
    public void knowsWhenTheForecastIsOver() throws Exception {
        Forecast f = new Forecast(data(true));
        long end = START + 168 * HOUR;
        assertFalse(f.expired(end - 1));
        assertTrue(f.expired(end));
        assertNull(f.hour(39.1, -77.1, end));
        assertTrue(f.days(39.1, -77.1, end).isEmpty());
        assertTrue(f.cities(Forecast.PRECIP, end).isEmpty());
        assertEquals(0, f.shading(Forecast.TEMP, end, 1, 1, -77.5, 39.5, .5, .5)[0]);
    }

    @Test
    public void mapCoversTheNext24Hours() throws Exception {
        Forecast f = new Forecast(data(false));
        assertEquals("0″", f.cities(Forecast.PRECIP, START).get(0).label);
        assertEquals("S 2.0″", f.cities(Forecast.PRECIP, START + 6 * HOUR).get(0).label);
        assertEquals("S 1.0″", f.cities(Forecast.PRECIP, START + 33 * HOUR).get(0).label); // 3 of 4 already fell
        assertEquals("7 mph", f.cities(Forecast.GUST, START).get(0).label);
        assertEquals("53°F", f.cities(Forecast.TEMP, START).get(0).label);
        assertEquals("55 mph", f.cities(Forecast.GUST, START + 165 * HOUR).get(0).label); // the last step
        assertEquals(0, f.shading(Forecast.PRECIP, START, 1, 1, -77.5, 39.5, .5, .5)[0]);
    }

    @Test
    public void choosesIconsFromStationReports() {
        assertEquals(Forecast.RAIN, Forecast.icon("Light Rain and Fog/Mist"));
        assertEquals(Forecast.ICE, Forecast.icon("Freezing Rain"));
        assertEquals(Forecast.SNOW, Forecast.icon("Heavy Snow"));
        assertEquals(Forecast.CLOUD, Forecast.icon("Partly Cloudy"));
        assertEquals(Forecast.SUN, Forecast.icon("Mostly Clear"));
        assertEquals(Forecast.CLOUD, Forecast.icon("Fog"));
    }

    @Test
    public void knowsDayFromNight() throws Exception {
        // sunrise 7:27 AM and sunset 4:58 PM in Washington on this day
        String day = "2027-01-04T";
        String format = "yyyy-MM-dd'T'HH:mmXXX";
        assertTrue(Forecast.night(38.9, -77.04, Forecast.parse(day + "06:45-05:00", format)));
        assertFalse(Forecast.night(38.9, -77.04, Forecast.parse(day + "08:00-05:00", format)));
        assertFalse(Forecast.night(38.9, -77.04, Forecast.parse(day + "16:30-05:00", format)));
        assertTrue(Forecast.night(38.9, -77.04, Forecast.parse(day + "17:30-05:00", format)));
        // and it is still light at 8:15 PM in June
        assertFalse(Forecast.night(38.9, -77.04, Forecast.parse("2027-06-21T20:15-04:00", format)));
    }
}
