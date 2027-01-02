package com.tcicerodev.rainy;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.os.Bundle;

/**
 * Shared by the three widgets. Android calls onUpdate when a widget is added and then every 30 minutes
 * (updatePeriodMillis). Widgets show the saved forecast at once, and WidgetJob fetches a newer one.
 */
abstract class BaseWidget extends AppWidgetProvider {

    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        Widgets.schedule(context);
        redraw(context);
    }

    @Override
    public void onAppWidgetOptionsChanged(Context context, AppWidgetManager manager, int id, Bundle options) {
        redraw(context); // resized
    }

    /** Reading the forecast is too slow for the main thread. */
    void redraw(Context context) {
        PendingResult result = goAsync();
        Context app = context.getApplicationContext();
        new Thread(() -> {
            try {
                Widgets.draw(app);
            } finally {
                if (result != null) result.finish();
            }
        }).start();
    }
}
