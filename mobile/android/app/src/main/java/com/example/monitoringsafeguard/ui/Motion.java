package com.example.monitoringsafeguard.ui;

import android.animation.ValueAnimator;
import android.os.Build;
import android.provider.Settings;
import android.view.View;
import android.view.animation.PathInterpolator;

/** Small, interruptible transitions. Never animate incoming video frames. */
public final class Motion {
    private Motion(){}
    public static boolean enabled(View view){
        if(Build.VERSION.SDK_INT>=26)return ValueAnimator.areAnimatorsEnabled();
        return Settings.Global.getFloat(view.getContext().getContentResolver(),Settings.Global.ANIMATOR_DURATION_SCALE,1f)>0f;
    }
    public static void enter(View view){
        view.animate().cancel();view.setAlpha(1);view.setTranslationY(0);
        if(!enabled(view))return;
        // Keep text fully opaque and buttons usable from the first frame.
        view.setTranslationY(Ui.dp(view.getContext(),4));
        view.animate().translationY(0).setDuration(140)
            .setInterpolator(new PathInterpolator(.16f,1f,.3f,1f)).start();
    }
    public static void fadeOut(View view){
        view.animate().cancel();
        if(view.getVisibility()!=View.VISIBLE||!enabled(view)){view.setAlpha(1);view.setVisibility(View.GONE);return;}
        view.animate().alpha(0).setDuration(140).withEndAction(()->{view.setVisibility(View.GONE);view.setAlpha(1);}).start();
    }
    public static void show(View view){view.animate().cancel();view.setAlpha(1);view.setVisibility(View.VISIBLE);}
}
