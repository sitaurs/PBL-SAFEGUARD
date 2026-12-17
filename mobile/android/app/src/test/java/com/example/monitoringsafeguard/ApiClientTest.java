package com.example.monitoringsafeguard;
import com.example.monitoringsafeguard.api.*;
import okhttp3.mockwebserver.*;
import okio.Buffer;
import org.json.*;
import org.junit.*;
import static org.junit.Assert.*;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

public class ApiClientTest {
    static class MemoryVault implements ApiClient.Vault {
        String session="{}",pending="{}";
        public synchronized JSONObject session() throws IOException{return ApiClient.object(session);}
        public synchronized void session(JSONObject value){session=value.toString();}
        public synchronized JSONObject pending() throws IOException{return ApiClient.object(pending);}
        public synchronized void pending(JSONObject value){pending=value.toString();}
        public synchronized void clear(){session="{}";pending="{}";}
    }
    MockWebServer server;MemoryVault vault;ApiClient api;
    static JSONObject session(String access,String refresh) {
        return ApiClient.json("access_token",access,"refresh_token",refresh,"token_type","Bearer","expires_in",900,
                "user",ApiClient.json("id","00000000-0000-4000-8000-000000000001","username","pic_lab","display_name","PIC","role","pic","active",true,"area_ids",new JSONArray()));
    }
    static MockResponse response(int code,JSONObject json){return new MockResponse().setResponseCode(code).setHeader("Content-Type","application/json").setBody(json.toString());}
    static JSONObject error(String code){return ApiClient.json("error",ApiClient.json("code",code,"message","Fixture error","request_id","00000000-0000-4000-8000-000000000014","details",new JSONArray()));}
    static JSONObject example(String name) throws Exception {
        try(InputStream in=ApiClientTest.class.getResourceAsStream("/backend_examples.json");ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] bytes=new byte[4096];int n;while((n=in.read(bytes))!=-1)out.write(bytes,0,n);
            return new JSONObject(new String(out.toByteArray(),java.nio.charset.StandardCharsets.UTF_8)).getJSONObject(name);
        }
    }
    @Test public void inactiveLoginDoesNotCreateAUsableSession() throws Exception {
        JSONObject value=session("inactive","inactive-refresh");value.getJSONObject("user").put("active",false);
        server.enqueue(response(200,value));
        assertThrows(ApiClient.Failure.class,()->api.login("inactive","example-only-pass-123"));
        assertEquals(0,vault.session().length());
    }
    @Test public void incompleteDashboardIsNotShownAsZeroIncidents() throws Exception {
        server.enqueue(response(200,new JSONObject()));
        assertThrows(IOException.class,()->api.get("/api/v1/dashboard",null));
    }
    @Before public void setup()throws Exception{
        server=new MockWebServer();server.start();vault=new MemoryVault();vault.session(session("old-access","old-refresh"));
        api=new ApiClient(server.url("/").toString(),vault,true);
    }
    @After public void close()throws Exception{server.shutdown();}
    @Test public void loginUsesUsernameAndNeverPutsCredentialsInUrl()throws Exception{
        server.enqueue(response(200,session("new-access","new-refresh")));
        api.login("pic_lab","example-only-pass-123");RecordedRequest request=server.takeRequest();
        assertEquals("/api/v1/auth/login",request.getPath());
        JSONObject body=new JSONObject(request.getBody().readUtf8());assertEquals("pic_lab",body.getString("username"));
        assertEquals("example-only-pass-123",body.getString("password"));assertNull(request.getHeader("Authorization"));
        assertEquals("new-access",vault.session().getString("access_token"));
    }
    @Test public void concurrent401RequestsRotateOnlyOnce()throws Exception{
        AtomicInteger refreshes=new AtomicInteger();
        server.setDispatcher(new Dispatcher(){@Override public MockResponse dispatch(RecordedRequest r){
            if(r.getPath().equals("/api/v1/auth/refresh")){
                refreshes.incrementAndGet();return response(200,session("new-access","new-refresh"));
            }
            if("Bearer old-access".equals(r.getHeader("Authorization")))return response(401,error("UNAUTHENTICATED"));
            return response(200,session("new-access","new-refresh").optJSONObject("user"));
        }});
        ExecutorService threads=Executors.newFixedThreadPool(4);List<Future<JSONObject>> values=new ArrayList<>();
        for(int n=0;n<4;n++)values.add(threads.submit(()->api.get("/api/v1/me",null)));
        for(Future<JSONObject> value:values)assertEquals("pic",value.get(5,TimeUnit.SECONDS).getString("role"));
        threads.shutdownNow();assertEquals(1,refreshes.get());assertEquals("new-refresh",vault.session().getString("refresh_token"));
    }
    @Test public void ambiguousRefreshIsNotRetriedAndClearsSession()throws Exception{
        server.enqueue(response(401,error("UNAUTHENTICATED")));
        server.enqueue(response(200,session("new-access","new-refresh")).setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY));
        assertThrows(IOException.class,()->api.get("/api/v1/me",null));
        assertEquals(2,server.getRequestCount());assertEquals(0,vault.session().length());
    }
    @Test public void retryAfterRestartReusesIdempotencyKeyWithCanonicalBody()throws Exception{
        server.enqueue(response(503,error("DEPENDENCY_UNAVAILABLE")));
        JSONObject body=ApiClient.json("status","accepted","expected_version",1,"note","Saya menerima.");
        assertThrows(ApiClient.Failure.class,()->api.mutate("PATCH","/api/v1/incidents/00000000-0000-4000-8000-000000000005/handling",body));
        RecordedRequest first=server.takeRequest();
        api=new ApiClient(server.url("/").toString(),vault,true);
        server.enqueue(response(200,example("Incident")));
        api.mutate("PATCH","/api/v1/incidents/00000000-0000-4000-8000-000000000005/handling",
                ApiClient.json("note","Saya menerima.","expected_version",1,"status","accepted"));
        RecordedRequest second=server.takeRequest();
        assertEquals(first.getHeader("Idempotency-Key"),second.getHeader("Idempotency-Key"));
        assertNotNull(second.getHeader("Authorization"));assertEquals(0,vault.pending().length());
    }
    @Test public void versionConflictDoesNotAutoRetryOrOverwrite()throws Exception{
        server.enqueue(response(409,error("VERSION_CONFLICT")));
        ApiClient.Failure failure=assertThrows(ApiClient.Failure.class,()->api.mutate("PATCH","/api/v1/incidents/00000000-0000-4000-8000-000000000005/handling",
                ApiClient.json("status","done","expected_version",4,"note","Sudah ditangani")));
        assertEquals("VERSION_CONFLICT",failure.code);assertEquals(1,server.getRequestCount());assertEquals(0,vault.pending().length());
    }
    @Test public void expiredCredentialReplayDoesNotGenerateANewKeyOnRetry()throws Exception{
        JSONObject body=ApiClient.json("name","STB fixture");
        for(int n=0;n<2;n++){
            server.enqueue(response(409,error("CREDENTIAL_REPLAY_EXPIRED")));
            assertThrows(ApiClient.Failure.class,()->api.mutate("POST","/api/v1/admin/gateways",body));
        }
        assertEquals(server.takeRequest().getHeader("Idempotency-Key"),server.takeRequest().getHeader("Idempotency-Key"));
    }
    @Test public void redirectDoesNotForwardBearerToAnotherOrigin()throws Exception{
        server.enqueue(new MockResponse().setResponseCode(307).setHeader("Location","https://example.invalid/steal"));
        assertThrows(ApiClient.Failure.class,()->api.get("/api/v1/me",null));assertEquals(1,server.getRequestCount());
    }
    @Test public void stale304NeverDisplaysCachedFrameAsLive()throws Exception{
        ApiClient.Picture old=new ApiClient.Picture(new byte[]{1,2},"\"fixture\"",System.currentTimeMillis()-10000);
        server.enqueue(new MockResponse().setResponseCode(304).setHeader("X-Frame-Age-Seconds","0"));
        ApiClient.Failure error=assertThrows(ApiClient.Failure.class,()->api.picture("/api/v1/cameras/00000000-0000-4000-8000-000000000004/preview",old,true));
        assertEquals("PREVIEW_STALE",error.code);
    }
    @Test public void stale200AndCrossOriginEvidenceAreRejected()throws Exception{
        server.enqueue(new MockResponse().setHeader("Content-Type","image/jpeg").setHeader("X-Captured-At",WireTime.utc(System.currentTimeMillis()))
                .setHeader("X-Frame-Age-Seconds","8").setBody(new Buffer().write(new byte[]{-1,-40,-1,-39})));
        assertThrows(ApiClient.Failure.class,()->api.picture("/api/v1/cameras/00000000-0000-4000-8000-000000000004/preview",null,true));
        assertThrows(IOException.class,()->api.picture("https://example.com/photo.jpg",null,false));
        assertEquals(1,server.getRequestCount());
    }
    @Test public void originAndTimestampValidationRespectBoundaries()throws Exception{
        for(String url:Arrays.asList("http://example.com/","https://user:pass@example.com/","https://example.com/path","https://api.example.invalid/"))
            assertThrows(IllegalArgumentException.class,()->new ApiClient(url,vault,false));
        assertEquals(WireTime.parse("2026-12-09T17:00:00Z"),WireTime.parse("2026-12-10T00:00:00+07:00"));
        assertThrows(IOException.class,()->WireTime.parse("2026-12-10T00:00:00"));
        assertThrows(IOException.class,()->WireTime.parse("2026-02-30T00:00:00Z"));
    }
    @Test public void liveUsesAuthenticatedWebSocketAndReceivesPushFrames()throws Exception{
        CountDownLatch received=new CountDownLatch(1);
        server.enqueue(response(200,ApiClient.json("origin","","video_available",false,"preferred","websocket")));
        server.enqueue(new MockResponse().withWebSocketUpgrade(new okhttp3.WebSocketListener(){
            @Override public void onOpen(okhttp3.WebSocket ws,okhttp3.Response response){ws.send(okio.ByteString.of((byte)1,(byte)2));}
            @Override public void onClosing(okhttp3.WebSocket ws,int code,String reason){ws.close(code,reason);}
        }));
        okhttp3.WebSocket ws=api.openLive("00000000-0000-4000-8000-000000000004",new okhttp3.WebSocketListener(){
            @Override public void onMessage(okhttp3.WebSocket socket,okio.ByteString bytes){
                if(bytes.size()==2)received.countDown();socket.close(1000,"done");
            }
        },false);
        try{
            assertTrue(received.await(5,TimeUnit.SECONDS));
            RecordedRequest discovery=server.takeRequest(5,TimeUnit.SECONDS);
            assertEquals("/api/v1/cameras/00000000-0000-4000-8000-000000000004/media",discovery.getPath());
            assertEquals("Bearer old-access",discovery.getHeader("Authorization"));
            RecordedRequest upgrade=server.takeRequest(5,TimeUnit.SECONDS);
            assertEquals("/api/v1/cameras/00000000-0000-4000-8000-000000000004/live?window=4",upgrade.getPath());
            assertEquals("Bearer old-access",upgrade.getHeader("Authorization"));
            assertEquals("websocket",upgrade.getHeader("Upgrade"));
        }finally{ws.cancel();}
    }
    @Test public void closedConnectionRetriesGetButNeverMutation()throws Exception{
        server.enqueue(new MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST));
        server.enqueue(response(200,session("old-access","old-refresh").getJSONObject("user")));
        assertEquals("pic",api.get("/api/v1/me",null).getString("role"));
        assertEquals(2,server.getRequestCount());
        server.enqueue(new MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST));
        assertThrows(IOException.class,()->api.mutate("POST","/api/v1/admin/gateways",ApiClient.json("name","fixture")));
        assertEquals(3,server.getRequestCount());assertEquals(1,vault.pending().length());
    }
}
