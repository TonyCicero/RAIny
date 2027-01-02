package com.tcicerodev.rainy;

import android.appwidget.AppWidgetManager;
import android.content.Context;
import android.content.Intent;

/** Home screen widget: the forecast map. Its button steps through the map types. */
public class MapWidget extends BaseWidget {

    static final String NEXT_MAP = "com.tcicerodev.rainy.NEXT_MAP";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (!NEXT_MAP.equals(intent.getAction())) {
            super.onReceive(context, intent);
            return;
        }
        int id = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
        if (id == AppWidgetManager.INVALID_APPWIDGET_ID) return;
        Widgets.nextLayer(context, id);
        redraw(context);
    }

    @Override
    public void onDeleted(Context context, int[] ids) {
        for (int id : ids) Widgets.forget(context, id);
    }
}
