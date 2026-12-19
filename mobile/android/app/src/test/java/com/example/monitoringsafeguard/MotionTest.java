package com.example.monitoringsafeguard;

import android.os.Looper;
import android.provider.Settings;
import android.view.View;
import com.example.monitoringsafeguard.ui.Motion;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.Config;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=24,manifest=Config.NONE)
public class MotionTest {
    @Test public void navigationContentNeverBecomesTransparentOrUnclickable(){
        View view=new View(RuntimeEnvironment.getApplication());view.setClickable(true);Motion.enter(view);
        assertEquals(1f,view.getAlpha(),0f);assertTrue(view.isClickable());
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(180));
        assertEquals(1f,view.getAlpha(),0f);
    }
    @Test public void systemDisabledAnimationIsRespected(){
        View view=new View(RuntimeEnvironment.getApplication());
        Settings.Global.putFloat(view.getContext().getContentResolver(),Settings.Global.ANIMATOR_DURATION_SCALE,0f);
        Motion.enter(view);assertEquals(0f,view.getTranslationY(),0f);assertEquals(1f,view.getAlpha(),0f);
    }
}
