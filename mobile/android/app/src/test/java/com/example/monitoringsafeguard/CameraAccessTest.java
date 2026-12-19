package com.example.monitoringsafeguard;

import com.example.monitoringsafeguard.api.*;
import okhttp3.*;
import okhttp3.mockwebserver.*;
import org.junit.*;
import java.util.concurrent.*;
import static org.junit.Assert.*;

public class CameraAccessTest {
    private MockWebServer server;private ApiClient api;
    private final String camera="00000000-0000-4000-8000-000000000004";
    @Before public void setup() throws Exception {
        server=new MockWebServer();server.start();ApiClientTest.MemoryVault vault=new ApiClientTest.MemoryVault();
        vault.session(ApiClientTest.session("test-access","test-refresh"));api=new ApiClient(server.url("/").toString(),vault,true);
    }
    @After public void close() throws Exception {server.shutdown();}
    private MockResponse route(){return ApiClientTest.response(200,ApiClient.json("origin","","video_available",true));}
    @Test public void preparationAndPlaybackReuseConnectionAndDoNotDownloadHiddenStreams() throws Exception {
        server.enqueue(route());api.prepareMedia(camera);api.prepareMedia(camera);
        assertEquals(1,server.getRequestCount());RecordedRequest prep=server.takeRequest();
        assertEquals("/api/v1/cameras/"+camera+"/media",prep.getPath());
        server.enqueue(new MockResponse().setBody("test media"));
        try(Response r=api.videoClient().newCall(new Request.Builder().url(api.mediaUrl(camera,"/video.ts"))
                .header("Authorization",api.mediaAuthorization()).build()).execute()){assertEquals("test media",r.body().string());}
        RecordedRequest play=server.takeRequest();assertEquals(1,play.getSequenceNumber());
        assertEquals("Bearer test-access",play.getHeader("Authorization"));assertEquals(2,server.getRequestCount());
    }
    @Test public void concurrentPreparationOfSameCameraSharesOneDiscovery() throws Exception {
        server.enqueue(route().setBodyDelay(100,TimeUnit.MILLISECONDS));ExecutorService pool=Executors.newFixedThreadPool(2);
        try{
            Future<?> first=pool.submit(()->{api.prepareMedia(camera);return null;});
            Future<?> second=pool.submit(()->{api.prepareMedia(camera);return null;});
            first.get(3,TimeUnit.SECONDS);second.get(3,TimeUnit.SECONDS);assertEquals(1,server.getRequestCount());
        }finally{pool.shutdownNow();}
    }
    @Test public void logoutCannotReusePreparedAccess() throws Exception {
        server.enqueue(route());api.prepareMedia(camera);api.clearLocalSession();
        assertThrows(java.io.IOException.class,()->api.prepareMedia(camera));assertEquals(1,server.getRequestCount());
    }
    @Test public void preparationRejectsUnsafeDiscoveredOriginBeforeSendingCredentials() throws Exception {
        server.enqueue(ApiClientTest.response(200,ApiClient.json("origin","http://example.com","video_available",true)));
        assertThrows(java.io.IOException.class,()->api.prepareMedia(camera));assertEquals(1,server.getRequestCount());
    }
}
