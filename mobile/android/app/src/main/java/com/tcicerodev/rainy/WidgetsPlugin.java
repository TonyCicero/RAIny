package com.tcicerodev.rainy;

import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Lets the pages tell the widgets which place is chosen. Called from site/shared.js. */
@CapacitorPlugin(name = "Widgets")
public class WidgetsPlugin extends Plugin {

    @PluginMethod
    public void setPlace(PluginCall call) {
        String name = call.getString("name");
        Double lat = call.getDouble("lat"), lon = call.getDouble("lon");
        if (name == null || lat == null || lon == null) {
            call.reject("name, lat and lon are required");
            return;
        }
        if (Widgets.setPlace(getContext(), name, lat, lon)) {
            Widgets.schedule(getContext());
            new Thread(() -> Widgets.draw(getContext())).start();
        }
        call.resolve();
    }
}
