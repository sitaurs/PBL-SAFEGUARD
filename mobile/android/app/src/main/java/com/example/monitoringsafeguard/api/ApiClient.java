package com.example.monitoringsafeguard.api;

import okhttp3.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.TimeUnit;

/** Wire client for contracts/backend-v1. All methods must run off the Android UI thread. */
public final class ApiClient {
    public interface Vault {
        JSONObject session() throws IOException;
        void session(JSONObject value) throws IOException;
        JSONObject pending() throws IOException;
        void pending(JSONObject value) throws IOException;
        void clear() throws IOException;
    }
    public static final class Failure extends IOException {
        public final int status;
        public final String code, requestId;
        public Failure(int status, String code, String message, String requestId) {
            super(message); this.status=status; this.code=code; this.requestId=requestId;
        }
    }
    public static final class Picture {
        public final byte[] bytes;
        public final String etag;
        public final long capturedAt;
        public Picture(byte[] bytes,String etag,long capturedAt) { this.bytes=bytes;this.etag=etag;this.capturedAt=capturedAt; }
    }
    private final HttpUrl base;
    private final Vault vault;
    private final OkHttpClient http;
    private final Object refreshLock = new Object(), mutationLock = new Object();
    private volatile Call imageCall;
    /** A screen owns only its GETs. Closing it must not cancel token rotation or mutations. */
    public static final class ReadScope {
        private final Set<Call> calls=new HashSet<>();
        private boolean cancelled;
        synchronized void add(Call call) throws IOException {
            if(cancelled)throw new java.io.InterruptedIOException("Screen closed");calls.add(call);
        }
        public synchronized void cancel(){cancelled=true;for(Call call:calls)call.cancel();calls.clear();}
    }
    private final ThreadLocal<ReadScope> readScope=new ThreadLocal<>();
    public JSONObject readWith(ReadScope scope,java.util.concurrent.Callable<JSONObject> action) throws Exception {
        readScope.set(scope);try{return action.call();}finally{readScope.remove();}
    }
    private final java.util.concurrent.ConcurrentHashMap<String,JSONObject> mediaRoutes=new java.util.concurrent.ConcurrentHashMap<>();
    private final java.util.concurrent.ConcurrentHashMap<String,Object> mediaLocks=new java.util.concurrent.ConcurrentHashMap<>();
    private final java.util.concurrent.ConcurrentHashMap<String,Long> warmedOrigins=new java.util.concurrent.ConcurrentHashMap<>();
    private final Object mediaWarmLock=new Object();
    private static final MediaType JSON = MediaType.get("application/json; charset=utf-8");
    public ApiClient(String origin,Vault vault,boolean allowLoopback) {
        base=HttpUrl.get(origin);
        boolean local=allowLoopback && base.scheme().equals("http") &&
                Arrays.asList("localhost","127.0.0.1","10.0.2.2","::1").contains(base.host());
        if ((!base.isHttps()&&!local)||!base.username().isEmpty()||!base.password().isEmpty()||
                !base.encodedPath().equals("/")||base.query()!=null||base.fragment()!=null||base.host().endsWith(".invalid"))
            throw new IllegalArgumentException("Gunakan alamat HTTPS backend tanpa path, akun, atau parameter.");
        this.vault=vault;
        http=new OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
                .connectionPool(new ConnectionPool(6,60,TimeUnit.SECONDS))
                .connectTimeout(8,TimeUnit.SECONDS).readTimeout(12,TimeUnit.SECONDS).callTimeout(20,TimeUnit.SECONDS).build();
    }
    public String origin() { return base.toString(); }
    private HttpUrl url(String path,Map<String,String> query) {
        if(!path.startsWith("/api/v1/")||path.contains("..")||path.contains("?")||path.contains("#")||path.contains("\\"))
            throw new IllegalArgumentException("Jalur API tidak diizinkan.");
        HttpUrl.Builder b=base.newBuilder().encodedPath(path);
        if(query!=null) for(Map.Entry<String,String> item:query.entrySet()) if(item.getValue()!=null)b.addQueryParameter(item.getKey(),item.getValue());
        return b.build();
    }
    public static JSONObject object(String value) throws IOException {
        try { return new JSONObject(value); } catch(JSONException ex) { throw new IOException("Respons layanan tidak valid."); }
    }
    public static JSONObject json(Object... values) {
        JSONObject out=new JSONObject();
        try { for(int i=0;i<values.length;i+=2)out.put(values[i].toString(),values[i+1]); }
        catch(JSONException ex) { throw new IllegalArgumentException(ex); }
        return out;
    }
    private byte[] read(Response r,int max) throws IOException {
        if(r.body()==null)return new byte[0];
        try(InputStream in=r.body().byteStream();ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buffer=new byte[8192];int n;
            while((n=in.read(buffer))!=-1) { if(out.size()+n>max)throw new IOException("Respons melebihi batas ukuran.");out.write(buffer,0,n); }
            return out.toByteArray();
        }
    }
    private Failure failure(Response r) {
        String code="HTTP_"+r.code(), message="Layanan mengembalikan kesalahan ("+r.code()+").",request="";
        try {
            JSONObject error=object(new String(read(r,2097152),StandardCharsets.UTF_8)).optJSONObject("error");
            if(error!=null) { code=error.optString("code",code);message=error.optString("message",message);request=error.optString("request_id",""); }
        } catch(IOException ignored) {}
        return new Failure(r.code(),code,message,request);
    }
    private Response execute(String method,String path,Map<String,String> query,JSONObject body,String access,String key,String etag,boolean picture) throws IOException {
        RequestBody data=body!=null?RequestBody.create(body.toString(),JSON):
                (method.equals("POST")||method.equals("PUT")||method.equals("PATCH")?RequestBody.create(new byte[0],null):null);
        Request.Builder b=new Request.Builder().url(url(path,query)).method(method,data).header("Accept",picture?"image/jpeg":"application/json");
        if(access!=null&&!access.isEmpty())b.header("Authorization","Bearer "+access);
        if(key!=null)b.header("Idempotency-Key",key);
        if(etag!=null)b.header("If-None-Match",etag);
        if(picture)b.tag("safeguard-image");
        // Route discovery should not consume the full REST timeout before a
        // camera can fall back to another playback path.
        boolean mediaLookup=method.equals("GET")&&path.endsWith("/media");
        OkHttpClient client=mediaLookup?http.newBuilder().callTimeout(4,TimeUnit.SECONDS).build():http;
        Call call=client.newCall(b.build());
        ReadScope scope=method.equals("GET")?readScope.get():null;
        if(scope!=null)scope.add(call);
        try {return call.execute();}
        catch(IOException ex) {
            // A reused connection may have closed at the proxy. GET is safe to repeat once.
            if(!method.equals("GET")||mediaLookup||call.isCanceled()||Thread.currentThread().isInterrupted())throw ex;
            Call retry=http.newBuilder().retryOnConnectionFailure(true).build().newCall(b.build());
            if(scope!=null)scope.add(retry);
            return retry.execute();
        }
    }
    public void login(String username,String password) throws IOException {
        try(Response r=execute("POST","/api/v1/auth/login",null,json("username",username,"password",password),null,null,null,false)) {
            if(!r.isSuccessful())throw failure(r);
            saveSession(object(new String(read(r,2097152),StandardCharsets.UTF_8)));
        }
    }
    private void saveSession(JSONObject value) throws IOException {
        ContractValidator.schema("Session",value);
        if(!value.optJSONObject("user").optBoolean("active")) {
            vault.clear();throw new Failure(401,"UNAUTHENTICATED","Akun tidak aktif.","");
        }
        if(value.optString("access_token").isEmpty()||value.optString("refresh_token").isEmpty()||
                !"Bearer".equals(value.optString("token_type"))||value.optJSONObject("user")==null)
            throw new IOException("Sesi dari server tidak lengkap.");
        try { vault.session(value);clearMediaPreparation(); } catch(IOException ex) { vault.clear();throw ex; }
    }
    private String access() throws IOException { return vault.session().optString("access_token",""); }
    public boolean hasSession() throws IOException {return !access().isEmpty();}
    /** Identity already held in the encrypted login session; contains no tokens. */
    public JSONObject cachedUser() throws IOException {
        JSONObject user=vault.session().optJSONObject("user");
        return user==null?new JSONObject():object(user.toString());
    }
    private void refresh(String oldAccess) throws IOException {
        synchronized(refreshLock) {
            if(!access().equals(oldAccess))return; // another request already rotated the token
            String token=vault.session().optString("refresh_token","");
            if(token.isEmpty())throw new Failure(401,"UNAUTHENTICATED","Silakan masuk kembali.","");
            try(Response r=execute("POST","/api/v1/auth/refresh",null,json("refresh_token",token),null,null,null,false)) {
                if(!r.isSuccessful()) { Failure error=failure(r);vault.clear();throw error; }
                saveSession(object(new String(read(r,2097152),StandardCharsets.UTF_8)));
            } catch(IOException ex) {
                // A lost refresh ACK may already have consumed the token. Never blindly reuse it.
                vault.clear();throw ex;
            }
        }
    }
    private Response authorized(String method,String path,Map<String,String> query,JSONObject body,String key,String etag,boolean picture) throws IOException {
        String token=access();
        if(token.isEmpty())throw new Failure(401,"UNAUTHENTICATED","Silakan masuk kembali.","");
        Response r=execute(method,path,query,body,token,key,etag,picture);
        if(r.code()!=401)return r;
        r.close();refresh(token);
        r=execute(method,path,query,body,access(),key,etag,picture);
        if(r.code()==401)vault.clear();
        return r;
    }
    public JSONObject get(String path,Map<String,String> query) throws IOException {
        try(Response r=authorized("GET",path,query,null,null,null,false)) {
            if(!r.isSuccessful())throw failure(r);
            JSONObject value=object(new String(read(r,2097152),StandardCharsets.UTF_8));
            ContractValidator.response("GET",path,value);return value;
        }
    }
    public JSONArray all(String path) throws IOException {
        JSONArray result=new JSONArray();Set<String> seen=new HashSet<>();String next=null;
        try {
            do {
                Map<String,String> q=new LinkedHashMap<>();q.put("limit","100");if(next!=null)q.put("cursor",next);
                JSONObject page=get(path,q);JSONArray data=page.getJSONArray("data");
                for(int n=0;n<data.length();n++)result.put(data.getJSONObject(n));
                if(result.length()>10000)throw new IOException("Terlalu banyak pilihan; persempit cakupan area.");
                JSONObject meta=page.getJSONObject("page");
                next=meta.getBoolean("has_more")?meta.optString("next_cursor",""):null;
                if(next!=null&&(next.isEmpty()||!seen.add(next)))throw new IOException("Cursor layanan tidak valid.");
            } while(next!=null);
        } catch(JSONException ex) {throw new IOException("Daftar pilihan layanan tidak valid.");}
        return result;
    }
    private static String canonical(Object value) throws JSONException {
        if(value instanceof JSONObject) {
            JSONObject input=(JSONObject)value;List<String> keys=new ArrayList<>();input.keys().forEachRemaining(keys::add);Collections.sort(keys);
            StringBuilder out=new StringBuilder("{");boolean first=true;
            for(String key:keys) { if(!first)out.append(',');first=false;out.append(JSONObject.quote(key)).append(':').append(canonical(input.get(key))); }
            return out.append('}').toString();
        }
        if(value instanceof JSONArray) {
            JSONArray array=(JSONArray)value;StringBuilder out=new StringBuilder("[");
            for(int i=0;i<array.length();i++) {if(i>0)out.append(',');out.append(canonical(array.get(i)));}return out.append(']').toString();
        }
        if(value==null||value==JSONObject.NULL)return "null";
        if(value instanceof String)return JSONObject.quote((String)value);
        if(value instanceof Boolean||value instanceof Number)return value.toString();
        throw new JSONException("Unsupported JSON value");
    }
    private String fingerprint(String method,String path,JSONObject body) throws IOException {
        try {
            String actor=vault.session().getJSONObject("user").getString("id");
            byte[] bytes=(actor+"\n"+method+"\n"+path+"\n"+canonical(body==null?JSONObject.NULL:body)).getBytes(StandardCharsets.UTF_8);
            byte[] hash=MessageDigest.getInstance("SHA-256").digest(bytes);StringBuilder out=new StringBuilder();
            for(byte b:hash)out.append(String.format(Locale.ROOT,"%02x",b&255));return out.toString();
        } catch(Exception ex) { throw new IOException("Tidak dapat menyiapkan aksi pengguna."); }
    }
    public JSONObject mutate(String method,String path,JSONObject body) throws IOException {
        String fingerprint=fingerprint(method,path,body), key;
        synchronized(mutationLock) {
            JSONObject pending=vault.pending(), item=pending.optJSONObject(fingerprint);
            long now=System.currentTimeMillis();
            if(item==null) { item=json("key",UUID.randomUUID().toString(),"created",now); }
            // Do not reuse a key beyond backend retention; an old uncertain action needs review.
            if(now-item.optLong("created")>7L*86400000)throw new Failure(409,"ACTION_EXPIRED","Aksi lama perlu diperiksa sebelum diulangi.","");
            key=item.optString("key");
            try { pending.put(fingerprint,item); } catch(JSONException ex) {throw new IOException(ex);}
            vault.pending(pending);
        }
        try(Response r=authorized(method,path,null,body,key,null,false)) {
            if(r.isSuccessful()) {
                JSONObject value=r.code()==204?new JSONObject():object(new String(read(r,2097152),StandardCharsets.UTF_8));
                if(r.code()!=204)ContractValidator.response(method,path,value);
                forget(fingerprint);return value;
            }
            Failure error=failure(r);
            if(r.code()<500&&r.code()!=429&&r.code()!=408&&!"CREDENTIAL_REPLAY_EXPIRED".equals(error.code))forget(fingerprint);
            throw error;
        }
        // Network/5xx/429 keeps the original key for an explicit retry of the same intended action.
    }
    private void forget(String fingerprint) throws IOException {
        synchronized(mutationLock) { JSONObject p=vault.pending();p.remove(fingerprint);vault.pending(p); }
    }
    public void logout() throws IOException {
        try(Response r=authorized("POST","/api/v1/auth/logout",null,null,null,null,false)) {
            if(r.code()!=204)throw failure(r);
        } finally { vault.clear();clearMediaPreparation(); }
    }
    public void clearLocalSession() throws IOException { vault.clear();clearMediaPreparation(); }
    private void clearMediaPreparation(){mediaRoutes.clear();warmedOrigins.clear();}
    private Response pictureResponse(String path,String etag) throws IOException {
        Response response=authorized("GET",path,null,null,null,etag,true);
        if(response.code()!=307)return response;
        String location=response.header("Location");response.close();
        if(location==null)throw new IOException("URL foto sementara tidak tersedia.");
        HttpUrl target;
        try {target=HttpUrl.get(location);}catch(IllegalArgumentException ex){throw new IOException("URL foto sementara tidak valid.");}
        if(!target.isHttps()||target.port()!=443||!target.username().isEmpty()||!target.password().isEmpty()||
                target.query()==null||target.fragment()!=null||target.host().endsWith(".invalid"))
            throw new IOException("URL foto sementara tidak aman.");
        Request request=new Request.Builder().url(target).header("Accept","image/jpeg").tag("safeguard-image").build();
        return http.newBuilder().followRedirects(true).followSslRedirects(false).retryOnConnectionFailure(true)
                .build().newCall(request).execute();
    }
    public Picture picture(String path,Picture cached,boolean preview) throws IOException {
        if(!path.matches("/api/v1/(cameras/[0-9a-fA-F-]{36}/preview|evidence/[0-9a-fA-F-]{36}/content)"))
            throw new IOException("Jalur gambar tidak diizinkan.");
        try(Response r=pictureResponse(path,cached==null?null:cached.etag)) {
            if(r.code()==304) {
                if(cached==null||!preview)throw new IOException("Gambar tersimpan tidak tersedia.");
                long age=System.currentTimeMillis()-cached.capturedAt;
                try { age=Math.max(age,(long)(Double.parseDouble(r.header("X-Frame-Age-Seconds","0"))*1000)); }
                catch(NumberFormatException ex) { throw new IOException("Umur frame tidak valid."); }
                if(age>5000)throw new Failure(503,"PREVIEW_STALE","Gambar kamera sudah basi.","");
                return cached;
            }
            if(!r.isSuccessful())throw failure(r);
            if(!r.header("Content-Type","").startsWith("image/jpeg"))throw new IOException("Respons bukan gambar JPEG.");
            long captured=0;
            if(preview) {
                captured=WireTime.parse(r.header("X-Captured-At",""));
                double age;
                try { age=Double.parseDouble(r.header("X-Frame-Age-Seconds","NaN")); }
                catch(NumberFormatException ex) { throw new IOException("Umur frame tidak valid."); }
                if(!Double.isFinite(age)||age>5||age<0||System.currentTimeMillis()-captured>5000)
                    throw new Failure(503,"PREVIEW_STALE","Gambar kamera sudah basi.","");
            }
            byte[] bytes=read(r,preview?1048576:5242880);
            if(bytes.length<4||(bytes[0]&255)!=255||(bytes[1]&255)!=216)throw new IOException("Gambar JPEG tidak valid.");
            return new Picture(bytes,r.header("ETag"),captured);
        } finally { imageCall=null; }
    }
    public JSONObject media(String camera) throws IOException {
        if(!camera.matches("[0-9a-fA-F-]{36}"))throw new IOException("Identitas kamera tidak valid.");
        synchronized(mediaLocks.computeIfAbsent(camera,key->new Object())){return discoverMedia(camera);}
    }
    private JSONObject discoverMedia(String camera) throws IOException {
        String account=cachedUser().optString("id");
        if(account.isEmpty())throw new Failure(401,"UNAUTHENTICATED","Silakan masuk kembali.","");
        JSONObject cached=mediaRoutes.get(camera);if(cached!=null&&System.currentTimeMillis()-cached.optLong("cached_at")<60000)return cached;
        JSONObject route;
        try{route=get("/api/v1/cameras/"+camera+"/media",null);}catch(Failure e){if(e.status!=404)throw e;route=json("origin","","video_available",false);}
        String origin=route.optString("origin","");
        if(!origin.isEmpty()){
            HttpUrl target;try{target=HttpUrl.get(origin);}catch(Exception e){throw new IOException("Tujuan live tidak valid.");}
            if(!target.isHttps()||target.port()!=443||!target.username().isEmpty()||!target.password().isEmpty()||!target.encodedPath().equals("/")||target.query()!=null||target.fragment()!=null)throw new IOException("Tujuan live tidak aman.");
            // An authenticated backend chooses the media origin. Tokens are sent
            // only to this explicit origin, never to an arbitrary redirect.
        }
        try{route.put("cached_at",System.currentTimeMillis());}catch(JSONException e){throw new IOException(e);}
        if(account.isEmpty()||!account.equals(cachedUser().optString("id")))throw new IOException("Sesi kamera berubah.");
        mediaRoutes.put(camera,route);return route;
    }
    /** REST and Media3 share this pool. No video bytes are requested by preparation. */
    public OkHttpClient videoClient(){
        return http.newBuilder().callTimeout(0,TimeUnit.SECONDS).readTimeout(7,TimeUnit.SECONDS).build();
    }
    public JSONObject prepareMedia(String camera) throws IOException {
        JSONObject route=media(camera);String target=route.optString("origin","");
        if(target.isEmpty()||HttpUrl.get(target).equals(base))return route;
        // Discovery normally passes through the stable API hostname. Warm the
        // explicit media hostname too, using its small authenticated JSON route.
        // Never open video.ts, a WebSocket or an encoder just to warm a card.
        synchronized(mediaWarmLock){
            long at=System.nanoTime();Long last=warmedOrigins.get(target);
            if(last!=null&&at-last<TimeUnit.SECONDS.toNanos(30))return route;
            String account=cachedUser().optString("id");
            Request req=new Request.Builder().url(target.replaceAll("/+$","")+"/api/v1/cameras/"+camera+"/media")
                .header("Authorization",mediaAuthorization()).header("Accept","application/json").build();
            Call call=http.newBuilder().callTimeout(4,TimeUnit.SECONDS).build().newCall(req);
            ReadScope scope=readScope.get();if(scope!=null)scope.add(call);
            try(Response response=call.execute()){
                if(!response.isSuccessful())throw failure(response);
                if(!response.header("Content-Type","").startsWith("application/json"))throw new IOException("Respons persiapan kamera tidak valid.");
                object(new String(read(response,65536),StandardCharsets.UTF_8));
            }
            if(account.isEmpty()||!account.equals(cachedUser().optString("id")))throw new IOException("Sesi kamera berubah.");
            warmedOrigins.put(target,System.nanoTime());
        }
        return route;
    }
    public String mediaUrl(String camera,String suffix) throws IOException {
        JSONObject route=media(camera);String origin=route.optString("origin","");if(origin.isEmpty())origin=base.toString();
        return origin.replaceAll("/+$","")+"/api/v1/cameras/"+camera+suffix;
    }
    public String mediaAuthorization() throws IOException{return "Bearer "+access();}
    public void refreshMediaSession() throws IOException{get("/api/v1/me",null);mediaRoutes.clear();}
    public WebSocket openLive(String camera,WebSocketListener listener,boolean refreshSession) throws IOException {
        if(!camera.matches("[0-9a-fA-F-]{36}"))throw new IOException("Identitas kamera tidak valid.");
        if(refreshSession)refreshMediaSession();
        Request request=new Request.Builder().url(mediaUrl(camera,"/live?window=4"))
                .header("Authorization",mediaAuthorization()).build();
        return http.newBuilder().readTimeout(0,TimeUnit.SECONDS).callTimeout(0,TimeUnit.SECONDS)
                .pingInterval(20,TimeUnit.SECONDS).build().newWebSocket(request,listener);
    }
    public void cancelImage() {
        for(Call call:http.dispatcher().queuedCalls())if("safeguard-image".equals(call.request().tag()))call.cancel();
        for(Call call:http.dispatcher().runningCalls())if("safeguard-image".equals(call.request().tag()))call.cancel();
    }
}
