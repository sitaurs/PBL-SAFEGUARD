package com.example.monitoringsafeguard;

import android.content.*;
import android.os.Looper;
import android.view.*;
import android.widget.*;
import com.example.monitoringsafeguard.api.*;
import com.example.monitoringsafeguard.ui.Ui;
import com.google.android.material.bottomnavigation.BottomNavigationView;
import okhttp3.mockwebserver.*;
import org.json.*;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import java.lang.reflect.Field;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.BooleanSupplier;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

/** Real Activity/Fragment lifecycle on the JVM, with every API request held back. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk=28)
public class CachedNavigationTest {
    private MockWebServer server;
    private final CountDownLatch release=new CountDownLatch(1);
    private Context context;
    private String origin,user;
    private ActivityController<? extends ApiActivity> screen;
    @Before public void setup() throws Exception {
        context=RuntimeEnvironment.getApplication();server=new MockWebServer();server.start();origin=server.url("/").toString();
        ApiClientTest.MemoryVault vault=new ApiClientTest.MemoryVault();vault.session(ApiClientTest.session("test-access","test-refresh"));
        user=vault.session().getJSONObject("user").getString("id");
        context.getSharedPreferences("safeguard_environment",Context.MODE_PRIVATE).edit().putString("origin",origin).commit();
        setBackend("activeOrigin",origin);setBackend("client",new ApiClient(origin,vault,true));
        server.setDispatcher(new Dispatcher(){@Override public MockResponse dispatch(RecordedRequest request) throws InterruptedException {
            release.await(30,TimeUnit.SECONDS);
            try{
                if(request.getPath().startsWith("/api/v1/me"))return ApiClientTest.response(200,vault.session().getJSONObject("user"));
                if(request.getPath().startsWith("/api/v1/areas"))return ApiClientTest.response(200,ApiClientTest.example("AreaPage"));
                return new MockResponse().setResponseCode(503);
            }catch(Exception ex){return new MockResponse().setResponseCode(500);}
        }});
        SafeGuardRepository cache=new SafeGuardRepository(context,origin,user);
        cache.save("bootstrap",ApiClient.json("user",vault.session().getJSONObject("user"),"areas",new JSONArray()));
        String home=R.id.nav_home+"/null/1/"+WireTime.utc(Ui.startOfToday())+"/{}";
        cache.save(home,ApiClientTest.example("Dashboard"));
        cache.save("/api/v1/cameras/{enabled=true, limit=20}",ApiClientTest.example("CameraPage"));
        cache.save("/api/v1/incidents/{limit=20}",ApiClientTest.example("IncidentPage"));cache.close();
        SafeGuardRepository probe=new SafeGuardRepository(context,origin,user);AtomicBoolean persisted=new AtomicBoolean();
        waitFor(()->{probe.read("/api/v1/incidents/{limit=20}",()->true,e->persisted.set(e!=null));return persisted.get();});probe.close();
    }
    private void setBackend(String name,Object value) throws Exception {Field f=Backend.class.getDeclaredField(name);f.setAccessible(true);f.set(null,value);}
    private void waitFor(BooleanSupplier condition) throws Exception {
        long end=System.nanoTime()+8_000_000_000L;
        while(!condition.getAsBoolean()&&System.nanoTime()<end){shadowOf(Looper.getMainLooper()).idle();Thread.sleep(10);}
        assertTrue("cached UI was not rendered while requests were waiting",condition.getAsBoolean());
    }
    private ApiActivity open(){screen=Robolectric.buildActivity(ApiActivity.class);screen.create().start().resume().visible().windowFocusChanged(true);return screen.get();}
    private boolean contains(View view,String text){
        if(view instanceof TextView&&((TextView)view).getText().toString().contains(text))return true;
        if(view instanceof ViewGroup)for(int n=0;n<((ViewGroup)view).getChildCount();n++)if(contains(((ViewGroup)view).getChildAt(n),text))return true;
        return false;
    }
    private boolean hasProgress(View view){
        if(view instanceof ProgressBar)return true;
        if(view instanceof ViewGroup)for(int i=0;i<((ViewGroup)view).getChildCount();i++)if(hasProgress(((ViewGroup)view).getChildAt(i)))return true;
        return false;
    }
    @Test public void firstVisitHasNoLoadingOverlay() throws Exception {
        ApiActivity activity=open();
        BottomNavigationView nav=activity.findViewById(R.id.bottom_navigation);nav.setSelectedItemId(R.id.nav_reports);
        waitFor(()->contains(activity.findViewById(R.id.content_host),"Rekap insiden"));
        assertFalse(hasProgress(activity.findViewById(R.id.content_host)));
        assertEquals(1f,activity.findViewById(R.id.content_body).getAlpha(),0f);
        nav.setSelectedItemId(R.id.nav_incidents);
        waitFor(()->contains(activity.findViewById(R.id.content_host),"Daftar insiden"));
        assertFalse(hasProgress(activity.findViewById(R.id.content_host)));
    }
    @Test public void incidentsRefreshWithoutBlanking() throws Exception {
        java.util.concurrent.atomic.AtomicInteger reads=new java.util.concurrent.atomic.AtomicInteger();
        server.setDispatcher(new Dispatcher(){@Override public MockResponse dispatch(RecordedRequest request){try{
            String path=request.getPath();
            if(path.startsWith("/api/v1/me"))return ApiClientTest.response(200,ApiClientTest.session("test-access","test-refresh").getJSONObject("user"));
            if(path.startsWith("/api/v1/areas"))return ApiClientTest.response(200,ApiClientTest.example("AreaPage"));
            if(path.startsWith("/api/v1/incidents")){
                JSONObject page=ApiClientTest.example("IncidentPage");
                page.getJSONArray("data").getJSONObject(0).put("camera_name",reads.incrementAndGet()>1?"Kamera terbaru":"Kamera pertama");
                return ApiClientTest.response(200,page);
            }
            return new MockResponse().setResponseCode(503);
        }catch(Exception ex){throw new AssertionError(ex);}}});
        ApiActivity activity=open();
        ((BottomNavigationView)activity.findViewById(R.id.bottom_navigation)).setSelectedItemId(R.id.nav_incidents);
        waitFor(()->contains(activity.findViewById(R.id.content_host),"Kamera pertama"));
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(4));
        assertTrue(contains(activity.findViewById(R.id.content_host),"Kamera pertama"));
        assertFalse(hasProgress(activity.findViewById(R.id.content_host)));
        waitFor(()->contains(activity.findViewById(R.id.content_host),"Kamera terbaru"));
        screen.pause().stop();int before=reads.get();
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(10));
        assertEquals("Background screen must stop polling",before,reads.get());
        screen.destroy();screen=null;
    }
    @After public void cleanup() throws Exception {
        release.countDown();if(screen!=null)screen.pause().stop().destroy();server.shutdown();setBackend("client",null);setBackend("activeOrigin",null);
    }
    @Test public void cachedTabsSurviveReopenAndRotation() throws Exception {
        ApiActivity activity=open();waitFor(()->contains(activity.findViewById(R.id.content_host),"Insiden hari ini"));
        BottomNavigationView nav=activity.findViewById(R.id.bottom_navigation);nav.setSelectedItemId(R.id.nav_cameras);
        waitFor(()->contains(activity.findViewById(R.id.content_host),"kamera terdaftar"));
        assertTrue(activity.getSupportFragmentManager().findFragmentById(R.id.content_host) instanceof MonitoringFragment.Cameras);
        nav.setSelectedItemId(R.id.nav_incidents);
        waitFor(()->contains(activity.findViewById(R.id.content_host),"Daftar insiden"));
        assertTrue(activity.getSupportFragmentManager().findFragmentById(R.id.content_host) instanceof MonitoringFragment.Incidents);
        screen.pause().stop().destroy();screen=null;
        ApiActivity reopened=open();waitFor(()->contains(reopened.findViewById(R.id.content_host),"Daftar insiden"));
        assertTrue(((TextView)reopened.findViewById(R.id.mode_banner)).getText().toString().contains("tersimpan"));
        screen.recreate();
        waitFor(()->contains(screen.get().findViewById(R.id.content_host),"Daftar insiden"));
    }
    private boolean hasVideo(ApiActivity activity){
        try{Field f=ApiActivity.class.getDeclaredField("videoCamera");f.setAccessible(true);return f.get(activity)!=null;}
        catch(Exception ex){throw new AssertionError(ex);}
    }
    @Test public void savedLivePosterSurvivesRotation() throws Exception {
        String camera=ApiClientTest.example("Camera").getString("id");
        LastFrameStore frames=new LastFrameStore(context,origin,user);
        frames.remember(camera,android.graphics.Bitmap.createBitmap(64,48,android.graphics.Bitmap.Config.ARGB_8888),System.currentTimeMillis()-60000);frames.close();
        screen=Robolectric.buildActivity(LiveCameraActivity.class,new Intent(context,LiveCameraActivity.class).putExtra("id",camera));
        screen.create().start().resume().visible();
        waitFor(()->hasVideo(screen.get())&&contains(screen.get().findViewById(R.id.content_host),"Gambar tersimpan"));
        screen.recreate();
        waitFor(()->hasVideo(screen.get())&&contains(screen.get().findViewById(R.id.content_host),"Gambar tersimpan"));
        assertEquals(View.GONE,screen.get().findViewById(R.id.bottom_navigation).getVisibility());
    }
}
