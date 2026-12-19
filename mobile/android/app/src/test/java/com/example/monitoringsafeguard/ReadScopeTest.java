package com.example.monitoringsafeguard;

import com.example.monitoringsafeguard.api.ApiClient;
import okhttp3.mockwebserver.*;
import org.junit.*;
import java.io.IOException;
import java.util.concurrent.*;
import static org.junit.Assert.*;

public class ReadScopeTest {
    private MockWebServer server;
    private ApiClient api;
    private ExecutorService pool;
    @Before public void setup() throws Exception {
        server=new MockWebServer();server.start();pool=Executors.newFixedThreadPool(2);
        ApiClientTest.MemoryVault v=new ApiClientTest.MemoryVault();v.session(ApiClientTest.session("access","refresh"));
        api=new ApiClient(server.url("/").toString(),v,true);
    }
    @After public void cleanup() throws Exception {pool.shutdownNow();server.shutdown();}
    @Test public void leavingScreenCancelsItsReadWithoutRetryingOrBlockingNextScreen() throws Exception {
        server.enqueue(new MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE));
        ApiClient.ReadScope scope=new ApiClient.ReadScope();
        Future<?> old=pool.submit(()->{try {api.readWith(scope,()->api.get("/api/v1/me",null));fail("request should cancel");}
            catch(Exception ex){assertTrue(ex instanceof IOException);}});
        assertNotNull(server.takeRequest(3,TimeUnit.SECONDS));scope.cancel();old.get(3,TimeUnit.SECONDS);
        server.enqueue(ApiClientTest.response(200,ApiClientTest.session("access","refresh").getJSONObject("user")));
        assertEquals("pic",api.get("/api/v1/me",null).getString("role"));
        assertEquals(2,server.getRequestCount());
    }
    @Test public void cancelledReadScopeDoesNotCancelAnExplicitMutation() throws Exception {
        server.enqueue(ApiClientTest.response(200,ApiClientTest.example("Incident")).setBodyDelay(200,TimeUnit.MILLISECONDS));
        ApiClient.ReadScope scope=new ApiClient.ReadScope();
        Future<?> mutation=pool.submit(()->{try {
            api.readWith(scope,()->api.mutate("PATCH","/api/v1/incidents/00000000-0000-4000-8000-000000000005/handling",
                    ApiClient.json("status","accepted","expected_version",1,"note","Saya menerima")));
        }catch(Exception ex){throw new RuntimeException(ex);}});
        assertNotNull(server.takeRequest(3,TimeUnit.SECONDS));scope.cancel();mutation.get(3,TimeUnit.SECONDS);
        assertEquals(1,server.getRequestCount());
    }
}
