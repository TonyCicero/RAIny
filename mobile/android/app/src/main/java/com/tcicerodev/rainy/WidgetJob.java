package com.tcicerodev.rainy;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Fetches new weather for the widgets when there is a connection. Android retries later if it fails. */
public class WidgetJob extends JobService {

    @Override
    public boolean onStartJob(JobParameters params) {
        new Thread(() -> {
            boolean done = Widgets.fetch(getApplicationContext());
            Widgets.draw(getApplicationContext());
            jobFinished(params, !done);
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return true;
    }
}
