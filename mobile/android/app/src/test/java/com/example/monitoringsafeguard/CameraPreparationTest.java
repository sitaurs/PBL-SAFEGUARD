package com.example.monitoringsafeguard;

import android.os.Looper;
import com.example.monitoringsafeguard.api.*;
import okhttp3.mockwebserver.*;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.Config;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
public class CameraPreparationTest {
    private MockWebServer server;private CameraPreparation preparation;
    private final String camera="00000000-0000-4000-8000-000000000004";
    @Before public void setup() throws Exception {
        server=new MockWebServer();server.start();ApiClientTest.MemoryVault vault=new ApiClientTest.MemoryVault();
        vault.session(ApiClientTest.session("access","refresh"));preparation=new CameraPreparation(new ApiClient(server.url("/").toString(),vault,true));
    }
    @After public void cleanup() throws Exception {preparation.close();server.shutdown();}
    @Test public void repeatedCardsSharePreparationAndNoStreamIsOpened() throws Exception {
        server.enqueue(ApiClientTest.response(200,ApiClient.json("origin","","video_available",true)));
        AtomicInteger ready=new AtomicInteger();
        preparation.prepare(camera,()->true,ok->{assertTrue(ok);ready.incrementAndGet();});
        preparation.prepare(camera,()->true,ok->{assertTrue(ok);ready.incrementAndGet();});
        long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(5);
        while(ready.get()<2&&System.nanoTime()<until){shadowOf(Looper.getMainLooper()).idle();Thread.sleep(10);}
        assertEquals(2,ready.get());preparation.maintain();assertEquals(1,server.getRequestCount());
        assertTrue(server.takeRequest().getPath().endsWith("/media"));
    }
    @Test public void leavingCameraPageCancelsOutstandingPreparationAndIgnoresLateCallbacks() throws Exception {
        server.enqueue(new MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE));AtomicInteger callbacks=new AtomicInteger();
        preparation.prepare(camera,()->true,ok->callbacks.incrementAndGet());
        assertNotNull(server.takeRequest(3,TimeUnit.SECONDS));preparation.stop();
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(40));preparation.maintain();
        assertEquals(0,callbacks.get());assertEquals(1,server.getRequestCount());
    }
}
