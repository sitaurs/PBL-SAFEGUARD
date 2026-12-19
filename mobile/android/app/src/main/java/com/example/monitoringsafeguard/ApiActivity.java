package com.example.monitoringsafeguard;

import android.content.Intent;
import android.graphics.BitmapFactory;
import android.os.*;
import android.util.LruCache;
import android.view.View;
import android.widget.*;
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.app.*;
import androidx.lifecycle.ViewModelProvider;
import androidx.fragment.app.Fragment;
import androidx.core.graphics.Insets;
import androidx.core.view.*;
import com.example.monitoringsafeguard.api.*;
import com.example.monitoringsafeguard.ui.Ui;
import com.example.monitoringsafeguard.ui.Motion;
import com.google.android.material.appbar.MaterialToolbar;
import com.google.android.material.bottomnavigation.BottomNavigationView;
import org.json.*;
import java.io.IOException;
import java.util.*;
import java.util.concurrent.*;

/** Native screens backed exclusively by the configured API. */
public class ApiActivity extends AppCompatActivity {
    private ApiClient api;
    private LinearLayout body;
    private TextView banner;
    private BottomNavigationView nav;
    private JSONObject me=new JSONObject();
    private final LinkedHashMap<String,String> areas=new LinkedHashMap<>();
    private final LinkedHashMap<String,JSONObject> rows=new LinkedHashMap<>();
    private final ExecutorService worker=Executors.newFixedThreadPool(4);
    private final LruCache<String,android.graphics.Bitmap> evidenceCache=new LruCache<String,android.graphics.Bitmap>(8*1024*1024) {
        @Override protected int sizeOf(String key,android.graphics.Bitmap value) {return Math.max(1,value.getByteCount());}
    };
    private final Handler handler=new Handler(Looper.getMainLooper());
    private int generation,section=R.id.nav_home,period=1,filterPeriod=3;
    private String incidentId,cameraId,nextCursor;
    private Map<String,String> incidentFilters=new LinkedHashMap<>();
    private final Set<String> cursors=new HashSet<>();
    private boolean visible,started,needsLogin,previewBusy,initializing;
    private LiveCamera liveCamera;
    private VideoCamera videoCamera;
    private final Set<String> webSocketCameras=new HashSet<>();
    private ImageStore images;
    private LastFrameStore lastFrames;
    private CameraPreparation cameraPreparation;
    private SafeGuardRepository repository;
    private String account;
    private boolean bootstrapped,sessionValidated;
    private int bootstrapGeneration;
    private boolean detail;
    private String scrollScope;
    private Runnable liveReady=()->{},liveWaiting=()->{};
    private final LinkedHashMap<String,JSONObject> screenCache=new LinkedHashMap<>();
    private final LinkedHashMap<String,JSONObject> cameraCache=new LinkedHashMap<>();
    private final LinkedHashMap<String,JSONObject> incidentCache=new LinkedHashMap<>();
    private final Map<String,Long> cacheTimes=new HashMap<>();
    private ImageView previewImage;
    private TextView previewStatus;
    private ApiClient.Picture cached;
    private interface Loaded { void accept(JSONObject value) throws Exception; }
    private ApiClient.ReadScope pageScope;
    private Future<?> pageTask;
    private boolean pageBusy,passiveRefresh;
    private String refreshKey;
    private Callable<JSONObject> refreshJob;
    private Loaded refreshView;
    private long lastRefresh;
    private final Runnable updates=new Runnable(){public void run(){
        if(!visible)return;
        if(cameraPreparation!=null&&section==R.id.nav_cameras&&cameraId==null)cameraPreparation.maintain();
        if(body!=null&&bootstrapped&&!pageBusy&&hasWindowFocus()&&cameraId==null&&refreshJob!=null
                &&section!=R.id.nav_profile&&section!=R.id.nav_reports&&rows.size()<=20
                &&SystemClock.elapsedRealtime()-lastRefresh>=3000){
            passiveRefresh=true;network(refreshKey,refreshJob,refreshView);
        }
        handler.postDelayed(this,1000);
    }};
    private void cancelPage(){
        if(pageScope!=null)pageScope.cancel();if(pageTask!=null)pageTask.cancel(true);pageBusy=false;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if(!Backend.hasSession(this)) { login();return; }
        api=Backend.client(this);setContentView(R.layout.activity_main);
        banner=findViewById(R.id.mode_banner);
        banner.setText("Menghubungkan pemantauan…");
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.main),(v,insets)->{
            Insets bars=insets.getInsets(WindowInsetsCompat.Type.systemBars());v.setPadding(bars.left,bars.top,bars.right,bars.bottom);return insets;
        });
        MaterialToolbar toolbar=findViewById(R.id.toolbar);
        toolbar.setNavigationIcon(R.drawable.ic_refresh);toolbar.setNavigationIconTint(Ui.PRIMARY);
        toolbar.setNavigationContentDescription("Muat ulang data");toolbar.setNavigationOnClickListener(v->{initialize();load();});
        nav=findViewById(R.id.bottom_navigation);
        try{
            me=api.cachedUser();account=me.getString("id");
            repository=new ViewModelProvider(this).get(SafeGuardViewModel.class).repository(this,api.origin(),account);header();
        }catch(Exception ex){login();return;}
        section=getPreferences(MODE_PRIVATE).getInt("section-"+SafeGuardRepository.scope(api.origin(),account),R.id.nav_home);
        try{
            JSONObject ui=new JSONObject(getPreferences(MODE_PRIVATE).getString("ui-"+SafeGuardRepository.scope(api.origin(),account),"{}"));
            period=Math.max(0,Math.min(2,ui.optInt("period",1)));filterPeriod=Math.max(0,Math.min(3,ui.optInt("filter_period",3)));
            JSONObject savedFilters=ui.optJSONObject("filters");
            if(savedFilters!=null)for(Iterator<String> keys=savedFilters.keys();keys.hasNext();){String key=keys.next();incidentFilters.put(key,savedFilters.getString(key));}
        }catch(JSONException ignored){}
        if(state!=null) {section=state.getInt("section",R.id.nav_home);incidentId=state.getString("incident");cameraId=state.getString("camera");}
        String filterCamera=getIntent().getStringExtra("filter_camera");
        if(filterCamera!=null)try{UUID.fromString(filterCamera);section=R.id.nav_incidents;incidentFilters.put("camera_id",filterCamera);}catch(IllegalArgumentException ignored){}
        detail=this instanceof IncidentDetailActivity||this instanceof LiveCameraActivity;
        if(detail){
            String id=getIntent().getStringExtra("id");
            try{UUID.fromString(id);}catch(Exception ex){finish();return;}
            incidentId=this instanceof IncidentDetailActivity?id:null;cameraId=this instanceof LiveCameraActivity?id:null;
            nav.setVisibility(View.GONE);toolbar.setNavigationIcon(androidx.appcompat.R.drawable.abc_ic_ab_back_material);
            toolbar.setNavigationContentDescription("Kembali");toolbar.setNavigationOnClickListener(v->finish());
        }
        nav.setSelectedItemId(section);
        attachScreen();
        nav.setOnItemSelectedListener(item->{
            if(section==item.getItemId()&&incidentId==null&&cameraId==null)return true;
            if(cameraPreparation!=null)cameraPreparation.stop();
            section=item.getItemId();incidentId=null;cameraId=null;
            getPreferences(MODE_PRIVATE).edit().putInt("section-"+SafeGuardRepository.scope(api.origin(),account),section).apply();
            attachScreen();return true;
        });
        repository.read("bootstrap",()->!isDestroyed(),entry->{
            if(!sessionValidated&&entry!=null)try{applyBootstrap(entry.value);}catch(Exception ignored){}
            if(!bootstrapped){bootstrapped=true;load();}
        });
        initialize();
        getOnBackPressedDispatcher().addCallback(this,new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                if(detail){finish();return;}
                if(incidentId!=null||cameraId!=null) {incidentId=null;cameraId=null;load();}
                else if(section!=R.id.nav_home)nav.setSelectedItemId(R.id.nav_home);
                else {setEnabled(false);getOnBackPressedDispatcher().onBackPressed();}
            }
        });
    }
    private void attachScreen(){
        String tag=detail?"detail":String.valueOf(section);
        Fragment current=getSupportFragmentManager().findFragmentById(R.id.content_host);
        if(current!=null&&tag.equals(current.getTag())){
            View view=current.getView();if(view!=null)screenAttached(view.findViewById(R.id.content_body));return;
        }
        // Save under the OLD destination before replacing its Fragment.
        if(body!=null&&body.getParent() instanceof ScrollView)rememberScroll(((ScrollView)body.getParent()).getScrollY());
        Fragment fragment=detail?new MonitoringFragment():section==R.id.nav_cameras?new MonitoringFragment.Cameras():
                section==R.id.nav_incidents?new MonitoringFragment.Incidents():section==R.id.nav_reports?new MonitoringFragment.Reports():
                section==R.id.nav_profile?new MonitoringFragment.Profile():new MonitoringFragment.Home();
        getSupportFragmentManager().beginTransaction().setReorderingAllowed(true).replace(R.id.content_host,fragment,tag).commitNow();
    }
    void screenAttached(LinearLayout content){
        body=content;if(api==null||account==null)return;
        scrollScope="scroll-"+SafeGuardRepository.scope(api.origin(),account)+"/"+section+"/"+incidentId+"/"+cameraId;
        if(bootstrapped)load();
    }
    void screenDetached(LinearLayout owner){if(body==owner){generation++;cancelPage();stopPreview();if(cameraPreparation!=null)cameraPreparation.stop();body=null;}}
    void rememberScroll(LinearLayout owner,int y){if(body==owner)rememberScroll(y);}
    void rememberScroll(int y){if(scrollScope!=null)getPreferences(MODE_PRIVATE).edit().putInt(scrollScope,Math.max(0,y)).apply();}
    private void restoreScroll(){
        if(body==null||!(body.getParent() instanceof ScrollView))return;
        final ScrollView scroll=(ScrollView)body.getParent();final int ticket=generation;
        final int y=getPreferences(MODE_PRIVATE).getInt(scrollScope,0);
        scroll.post(()->{if(!isDestroyed()&&ticket==generation)scroll.scrollTo(0,y);});
    }
    private void openIncident(String id){startActivity(new Intent(this,IncidentDetailActivity.class).putExtra("id",id));}
    private void openCamera(String id){startActivity(new Intent(this,LiveCameraActivity.class).putExtra("id",id));}
    private void initialize() {
        if(initializing)return;initializing=true;
        final int initTicket=++bootstrapGeneration;
        worker.execute(()->{try{
            JSONObject user=api.get("/api/v1/me",null);
            if(!user.optBoolean("active"))throw new ApiClient.Failure(401,"UNAUTHENTICATED","Akun tidak aktif.","");
            if(!account.equals(user.optString("id")))throw new ApiClient.Failure(401,"UNAUTHENTICATED","Identitas sesi berubah.","");
            JSONArray all=new JSONArray();String cursor=null;Set<String> seen=new HashSet<>();
            do {
                Map<String,String> q=new LinkedHashMap<>();q.put("limit","100");if(cursor!=null)q.put("cursor",cursor);
                JSONObject page=api.get("/api/v1/areas",q);JSONArray list=page.getJSONArray("data");
                for(int i=0;i<list.length();i++)all.put(list.getJSONObject(i));
                cursor=cursor(page);if(cursor!=null&&!seen.add(cursor))throw new IOException("Cursor area berulang.");
            } while(cursor!=null);
            JSONObject value=ApiClient.json("user",user,"areas",all);
            repository.save("bootstrap",value);
            runOnUiThread(()->{if(isDestroyed()||initTicket!=bootstrapGeneration)return;
                boolean permissionsChanged=!me.optString("role").equals(user.optString("role"))||
                    !String.valueOf(me.optJSONArray("area_ids")).equals(String.valueOf(user.optJSONArray("area_ids")));
                initializing=false;sessionValidated=true;
                try{applyBootstrap(value);
                    if(permissionsChanged){screenCache.clear();cameraCache.clear();incidentCache.clear();repository.invalidatePages();}
                    if(!bootstrapped||permissionsChanged){bootstrapped=true;load();}}
                catch(Exception ex){error(ex);}
            });
        }catch(Exception ex){runOnUiThread(()->{if(isDestroyed()||initTicket!=bootstrapGeneration)return;
            initializing=false;sessionValidated=false;
            if(ex instanceof ApiClient.Failure&&Arrays.asList(401,403).contains(((ApiClient.Failure)ex).status))error(ex);
            else banner.setText("Belum terhubung · menampilkan data tersimpan bila tersedia");
        });}});
    }
    private void applyBootstrap(JSONObject value) throws Exception {
        me=value.getJSONObject("user");areas.clear();JSONArray all=value.getJSONArray("areas");
        for(int i=0;i<all.length();i++){JSONObject area=all.getJSONObject(i);areas.put(area.getString("id"),area.getString("name"));}
        header();
    }
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);out.putInt("section",section);out.putString("incident",incidentId);out.putString("camera",cameraId);
    }
    @Override protected void onStart() {
        super.onStart();visible=true;handler.removeCallbacks(updates);handler.postDelayed(updates,1000);
        if(!Backend.hasSession(this)){login();return;}
        if(needsLogin) {login();return;}
        if(started) {sessionValidated=false;initialize();}
        // A retained repository can return synchronously during onCreate,
        // before this Activity is visible. Start live playback only now.
        if(bootstrapped&&(started||cameraId!=null||section==R.id.nav_cameras))load();started=true;
    }
    @Override protected void onStop() {
        visible=false;initializing=false;bootstrapGeneration++;generation++;cancelPage();handler.removeCallbacks(updates);stopPreview();if(cameraPreparation!=null)cameraPreparation.stop();super.onStop();
    }
    @Override protected void onDestroy() {worker.shutdownNow();evidenceCache.evictAll();if(images!=null)images.close();if(lastFrames!=null)lastFrames.close();if(cameraPreparation!=null)cameraPreparation.close();super.onDestroy();}
    private void header() {
        ((TextView)findViewById(R.id.tv_user_greeting)).setText("Halo, "+me.optString("display_name")+"  ·  "+me.optString("role").toUpperCase(java.util.Locale.ROOT));
        if(images==null)images=new ImageStore(this,api,me.optString("id"));
        if(lastFrames==null)lastFrames=new LastFrameStore(this,api.origin(),me.optString("id"));
        if(cameraPreparation==null)cameraPreparation=new CameraPreparation(api);
    }
    private void login() {
        if(cameraPreparation!=null)cameraPreparation.close();
        needsLogin=true;generation++;bootstrapGeneration++;if(repository!=null)repository.clear();if(images!=null)images.clear();if(lastFrames!=null)lastFrames.clear();screenCache.clear();cameraCache.clear();incidentCache.clear();if(api!=null)try{api.clearLocalSession();}catch(IOException ignored){}
        if(!visible&&started)return;
        startActivity(new Intent(this,LoginActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK|Intent.FLAG_ACTIVITY_CLEAR_TASK));finish();
    }
    private void error(Exception ex) {
        initializing=false;cancelPage();refreshJob=null;
        if(ex instanceof ApiClient.Failure) {
            ApiClient.Failure failure=(ApiClient.Failure)ex;
            if(failure.status==401) {login();return;}
        }
        if(!Backend.hasSession(this)) {login();return;}
        if(body==null||(!visible&&started))return;
        generation++;
        if(ex instanceof ApiClient.Failure&&Arrays.asList(403,404).contains(((ApiClient.Failure)ex).status)){
            screenCache.clear();cameraCache.clear();incidentCache.clear();repository.invalidatePages();
        }
        stopPreview();body.removeAllViews();
        Ui.title(this,body,"Data belum dapat dimuat");
        Ui.hint(this,body,ex.getMessage()==null?"Periksa koneksi ke layanan SafeGuard.":ex.getMessage());
        if(ex instanceof ApiClient.Failure)Ui.hint(this,body,"Kode: "+((ApiClient.Failure)ex).code);
        Ui.hint(this,body,"Data lama tidak ditampilkan sebagai keadaan terbaru.");
        Ui.button(this,body,"Coba muat ulang",v->load());
        Ui.button(this,body,"Keluar dari perangkat",v->logout());
    }
    private void network(Callable<JSONObject> job,Loaded loaded) {
        String key=section+"/"+String.valueOf(incidentId)+"/"+period+"/"+WireTime.utc(Ui.startOfToday())+"/"+new TreeMap<>(incidentFilters);
        network(key,job,loaded);
    }
    private void network(String key,Callable<JSONObject> job,Loaded loaded) {
        boolean passive=passiveRefresh;passiveRefresh=false;cancelPage();
        int ticket=passive?generation:++generation;
        if(!passive){stopPreview();body.removeAllViews();}
        refreshKey=key;refreshJob=job;refreshView=loaded;
        final ApiClient.ReadScope scope=new ApiClient.ReadScope();pageScope=scope;pageBusy=true;
        lastRefresh=SystemClock.elapsedRealtime();
        JSONObject cached=key.isEmpty()?null:screenCache.get(key);
        final boolean[] showingCache={passive},fresh={false},refreshFailed={false};
        if(!passive&&cached!=null){
            try{loaded.accept(new JSONObject(cached.toString()));body.setTag(cached.toString());showingCache[0]=true;banner.setText("Data tersimpan · "+cacheTime(cacheTimes.getOrDefault(key,0L))+" · menyegarkan…");Motion.enter(body);restoreScroll();}
            catch(Exception ex){screenCache.remove(key);body.removeAllViews();loading();}
        }else if(!passive){banner.setText("Data diperbarui di latar belakang");loading();}
        if(!passive&&cached==null&&!key.isEmpty()&&repository!=null)repository.read(key,()->!isDestroyed()&&ticket==generation&&!fresh[0],entry->{
            if(entry==null)return;
            try{body.removeAllViews();loaded.accept(entry.value);body.setTag(entry.value.toString());showingCache[0]=true;
                screenCache.put(key,entry.value);cacheTimes.put(key,entry.at);
                banner.setText("Data tersimpan · "+cacheTime(entry.at)+(refreshFailed[0]?" · belum berhasil diperbarui":" · menyegarkan…"));Motion.enter(body);restoreScroll();
            }catch(Exception ignored){body.removeAllViews();loading();}
        });
        pageTask=worker.submit(()->{
            try {JSONObject value=api.readWith(scope,job);if(!key.isEmpty()&&repository!=null)repository.save(key,value);runOnUiThread(()->{
                if(isDestroyed()||ticket!=generation)return;
                fresh[0]=true;pageBusy=false;
                if(!key.isEmpty()){screenCache.put(key,value);cacheTimes.put(key,System.currentTimeMillis());while(screenCache.size()>30)screenCache.remove(screenCache.keySet().iterator().next());}
                if(showingCache[0]&&value.toString().equals(screenCacheValue(body))) {banner.setText("Diperbarui "+shortTime(System.currentTimeMillis()));return;}
                if(body.getParent() instanceof ScrollView&&showingCache[0])rememberScroll(((ScrollView)body.getParent()).getScrollY());
                if(passive)generation++;
                body.removeAllViews();
                try {loaded.accept(value);body.setTag(value.toString());banner.setText("Diperbarui "+shortTime(System.currentTimeMillis()));if(!showingCache[0])Motion.enter(body);restoreScroll();} catch(Exception ex){error(ex);}
            });} catch(Exception ex) {runOnUiThread(()->{if(!isDestroyed()&&ticket==generation){
                refreshFailed[0]=true;pageBusy=false;
                if(ex instanceof ApiClient.Failure&&Arrays.asList(401,403,404).contains(((ApiClient.Failure)ex).status)){fresh[0]=true;error(ex);}
                else if(showingCache[0])banner.setText("Koneksi terputus · data tersimpan, belum diperbarui");
                else error(ex);
            }});}
        });
    }
    private static String screenCacheValue(View view){return view.getTag() instanceof String?(String)view.getTag():"";}
    private static String cacheTime(long at){return new java.text.SimpleDateFormat("dd MMM HH.mm",new java.util.Locale("id","ID")).format(new java.util.Date(at));}
    private static String shortTime(long at){return new java.text.SimpleDateFormat("HH.mm",java.util.Locale.ROOT).format(new java.util.Date(at));}
    private void loading(){
        body.setTag(null);
        Ui.title(this,body,incidentId!=null?"Detail insiden":section==R.id.nav_cameras?"Kamera":
                section==R.id.nav_incidents?"Daftar insiden":section==R.id.nav_reports?"Rekap insiden":
                section==R.id.nav_profile?"Profil":"Kondisi area");
        Ui.hint(this,body,"Data dari layanan SafeGuard akan tampil di halaman ini.");
    }
    private static String cursor(JSONObject page) throws IOException {
        JSONObject meta=page.optJSONObject("page");
        if(meta==null)throw new IOException("Metadata halaman tidak tersedia.");
        if(!meta.optBoolean("has_more"))return null;
        String next=meta.optString("next_cursor","");
        if(next.isEmpty()||"null".equals(next))throw new IOException("Cursor halaman tidak valid.");
        return next;
    }
    private void load() {
        if(body==null||isFinishing())return;
        cancelPage();passiveRefresh=false;refreshJob=null;
        getPreferences(MODE_PRIVATE).edit().putString("ui-"+SafeGuardRepository.scope(api.origin(),account),
            ApiClient.json("period",period,"filter_period",filterPeriod,"filters",new JSONObject(incidentFilters)).toString()).apply();
        if(me.optString("id").isEmpty()) {initialize();return;}
        rows.clear();cursors.clear();nextCursor=null;
        if(incidentId!=null) {loadIncident();return;}
        if(cameraId!=null) {loadCamera();return;}
        if(section==R.id.nav_cameras||section==R.id.nav_incidents)loadPage(null);
        else if(section==R.id.nav_reports)loadReport();
        else if(section==R.id.nav_profile)loadProfile();
        else network(()->api.get("/api/v1/dashboard",Collections.singletonMap("timezone",TimeZone.getDefault().getID())),this::dashboard);
    }
    private void dashboard(JSONObject d) {
        LinearLayout hero=Ui.card(this,body);hero.setBackground(Ui.background(Ui.LIME,16,this));
        Ui.text(this,hero,"SAFEGUARD  /  PEMANTAUAN APD",11,Ui.PRIMARY,true);
        Ui.text(this,hero,d.optInt("cameras_online")+" kamera online",30,Ui.INK,true);
        Ui.text(this,hero,areas.size()==1?Ui.join(areas.values()):areas.size()+" area terdaftar",13,Ui.MUTED,true);
        Ui.title(this,body,"Kondisi hari ini");
        LinearLayout row=Ui.row(this,body);metricTile(row,"Insiden hari ini",d.optInt("incidents_today"),Ui.INK);metricTile(row,"Masih aktif",d.optInt("incidents_active"),Ui.RED);
        row=Ui.row(this,body);metricTile(row,"Kamera offline",d.optInt("cameras_offline"),Ui.AMBER);metricTile(row,"Belum terpantau",d.optInt("monitoring_unavailable"),Ui.MUTED);
        Ui.title(this,body,"Akses cepat");
        Ui.button(this,body,"Buka monitoring kamera  →",v->nav.setSelectedItemId(R.id.nav_cameras));
        Ui.button(this,body,"Lihat insiden & penanganan  →",v->nav.setSelectedItemId(R.id.nav_incidents));
        Ui.hint(this,body,"\nKamera online menunjukkan koneksi perangkat. Status inferensi terlihat pada masing-masing kamera.");
    }
    private void metricTile(LinearLayout row,String label,int value,int color){
        LinearLayout tile=Ui.column(this);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.setMargins(0,Ui.dp(this,6),Ui.dp(this,8),Ui.dp(this,6));tile.setLayoutParams(lp);tile.setPadding(Ui.dp(this,16),Ui.dp(this,16),Ui.dp(this,12),Ui.dp(this,16));tile.setBackground(Ui.background(android.graphics.Color.WHITE,18,this));row.addView(tile);Ui.text(this,tile,String.valueOf(value),30,color,true);Ui.hint(this,tile,label);
    }
    private void metric(String label,int value,int color) {LinearLayout c=Ui.card(this,body);Ui.text(this,c,String.valueOf(value),27,color,true);Ui.hint(this,c,label);}
    private static String ppe(String type) {
        return "no_helmet".equals(type)?"Tanpa helm":"no_vest".equals(type)?"Tanpa rompi":"Pelanggaran helm dan rompi";
    }
    private static String status(String value) {
        switch(value) {
            case "active": return "Masih aktif";
            case "ended": return "Sudah berakhir";
            case "ok": return "Tersedia";
            case "lost": return "Terputus";
            case "new": return "Baru";
            case "accepted": return "Diterima";
            case "in_progress": return "Ditangani";
            case "done": return "Selesai";
            case "online": return "Online";
            case "offline": return "Offline";
            case "running": return "Berjalan";
            case "paused": return "Dijeda";
            case "unavailable": return "Tidak tersedia";
            case "awaiting": return "Menunggu";
            case "unknown": return "Belum diketahui";
            default: return value;
        }
    }
    private static android.graphics.Bitmap decode(ApiClient.Picture result) throws IOException {
        android.graphics.BitmapFactory.Options o = new android.graphics.BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(result.bytes,0,result.bytes.length,o);
        if(o.outWidth<=0||o.outHeight<=0||(long)o.outWidth*o.outHeight>20000000)
            throw new IOException("Ukuran gambar tidak valid.");
        o.inJustDecodeBounds=false;o.inSampleSize=1;
        while(Math.max(o.outWidth,o.outHeight)/o.inSampleSize>1280)o.inSampleSize*=2;
        android.graphics.Bitmap bitmap=BitmapFactory.decodeByteArray(result.bytes,0,result.bytes.length,o);
        if(bitmap==null)throw new IOException("JPEG tidak dapat ditampilkan.");
        return bitmap;
    }
    private void loadPage(String cursor) {
        boolean incidents=section==R.id.nav_incidents;
        String path=incidents?"/api/v1/incidents":"/api/v1/cameras";
        final LinkedHashMap<String,JSONObject> previousRows=new LinkedHashMap<>(rows);
        final Set<String> previousCursors=new HashSet<>(cursors);
        Map<String,String> query=new LinkedHashMap<>(incidents?incidentFilters:Collections.emptyMap());
        query.put("limit","20");if(!incidents)query.put("enabled","true");if(cursor!=null)query.put("cursor",cursor);
        network(path+"/"+new TreeMap<>(query),()->api.get(path,query),page->{
            rows.clear();cursors.clear();if(cursor!=null){rows.putAll(previousRows);cursors.addAll(previousCursors);}
            JSONArray data=page.getJSONArray("data");
            for(int i=0;i<data.length();i++) {JSONObject row=data.getJSONObject(i);rows.put(row.getString("id"),row);}
            nextCursor=cursor(page);
            if(nextCursor!=null&&!cursors.add(nextCursor))throw new IOException("Cursor halaman berulang.");
            Ui.title(this,body,incidents?"Daftar insiden":"Kamera");
            if(incidents)Ui.button(this,body,"Filter tanggal, area, APD, dan status",v->filters());
            Ui.hint(this,body,rows.size()+(incidents?" kejadian":" kamera terdaftar")+(nextCursor!=null?" · geser untuk memuat lainnya":""));
            int prepared=0;
            for(JSONObject row:rows.values()) {
                LinearLayout card=Ui.card(this,body);
                if(incidents) {
                    incidentCache.put(row.optString("id"),row);
                    final int cardTicket=generation;
                    JSONObject ev=row.optJSONObject("primary_evidence");
                    if(ev!=null&&images!=null){ImageView thumbnail=new ImageView(this);thumbnail.setScaleType(ImageView.ScaleType.CENTER_CROP);thumbnail.setLayoutParams(new LinearLayout.LayoutParams(-1,Ui.dp(this,142)));thumbnail.setBackground(Ui.background(Ui.BG,12,this));card.addView(thumbnail);images.load(ev,thumbnail,null,()->cardTicket==generation&&!isDestroyed());}
                    Ui.text(this,card,ppe(row.optString("violation_type")),18,Ui.INK,true);
                    Ui.hint(this,card,row.optString("area_name")+" • "+row.optString("camera_name")+"\n"+WireTime.display(row.optString("started_at")));
                    Ui.text(this,card,"Deteksi: "+status(row.optString("detection_status")),14,"active".equals(row.optString("detection_status"))?Ui.RED:Ui.GREEN,true);
                    Ui.chip(this,card,status(row.optString("handling_status")),"done".equals(row.optString("handling_status"))?Ui.GREEN:Ui.AMBER);
                    Ui.button(this,card,"Detail insiden",v->openIncident(row.optString("id")));
                } else {
                    final String id=row.optString("id");final int cardTicket=generation;
                    cameraCache.put(row.optString("id"),row);
                    if(repository!=null)repository.save("camera/"+row.optString("id"),row);
                    FrameLayout imageBox=new FrameLayout(this);imageBox.setBackground(Ui.background(Ui.BG,14,this));
                    card.addView(imageBox,new LinearLayout.LayoutParams(-1,Ui.dp(this,160)));
                    ImageView thumbnail=new ImageView(this);thumbnail.setScaleType(ImageView.ScaleType.CENTER_CROP);
                    imageBox.addView(thumbnail,new FrameLayout.LayoutParams(-1,-1));
                    TextView posterNote=new TextView(this);posterNote.setText("Belum ada gambar tersimpan");posterNote.setTextColor(Ui.MUTED);posterNote.setTextSize(12);
                    posterNote.setPadding(Ui.dp(this,10),Ui.dp(this,6),Ui.dp(this,10),Ui.dp(this,6));posterNote.setBackgroundColor(0xeefef8f3);
                    imageBox.addView(posterNote,new FrameLayout.LayoutParams(-1,-2,android.view.Gravity.BOTTOM));
                    if(lastFrames!=null)lastFrames.load(id,()->!isDestroyed()&&cardTicket==generation,entry->{
                        if(entry==null)return;thumbnail.setImageBitmap(entry.bitmap);posterNote.setText("Gambar tersimpan · "+cacheTime(entry.at));
                    });
                    Ui.chip(this,card,status(row.optString("connectivity")).toUpperCase(java.util.Locale.ROOT),"online".equals(row.optString("connectivity"))?Ui.GREEN:Ui.MUTED);
                    Ui.text(this,card,row.optString("name"),18,Ui.INK,true);
                    Ui.hint(this,card,areas.getOrDefault(row.optString("area_id"),"Area")+" • "+row.optString("source_camera_id"));
                    Ui.text(this,card,"Koneksi: "+status(row.optString("connectivity"))+" • monitoring: "+status(row.optString("monitoring")),14,Ui.INK,true);
                    Ui.hint(this,card,"FPS: "+(row.isNull("fps")?"Belum diketahui":row.optString("fps"))+
                            "\nTerakhir terlihat: "+WireTime.display(row.optString("last_seen_at"))+(row.optBoolean("is_stale")?" • data basi":""));
                    TextView access=Ui.text(this,card,"Ketuk kartu untuk membuka live  →",13,Ui.PRIMARY,true);
                    View clickable=(View)card.getParent();clickable.setClickable(true);clickable.setFocusable(true);
                    clickable.setContentDescription("Buka live "+row.optString("name"));clickable.setOnClickListener(v->openCamera(id));
                    if(visible&&cameraPreparation!=null&&"online".equals(row.optString("connectivity"))&&prepared++<3){
                        access.setText("Menyiapkan akses… · ketuk untuk live  →");
                        cameraPreparation.prepare(id,()->visible&&!isDestroyed()&&cardTicket==generation,ready->{
                            access.setText(ready?"Akses disiapkan · ketuk untuk live  →":"Ketuk untuk mencoba live  →");
                        });
                    }
                }
            }
            if(rows.isEmpty())Ui.hint(this,body,"Belum ada data yang sesuai.");
            if(nextCursor!=null)Ui.button(this,body,"Muat lebih banyak",v->loadPage(nextCursor));
        });
    }
    private Spinner field(LinearLayout form,String title,List<String> options,int selected) {
        Ui.hint(this,form,title);Spinner v=new Spinner(this);Ui.bindSpinner(this,v,options);
        v.setSelection(selected);v.setLayoutParams(new LinearLayout.LayoutParams(-1,Ui.dp(this,52)));form.addView(v);return v;
    }
    private void filters() {
        worker.execute(()->{
            try {JSONArray cameras=api.all("/api/v1/cameras");runOnUiThread(()->{if(!isDestroyed())filtersForm(cameras);});}
            catch(Exception ex){runOnUiThread(()->{if(!isDestroyed())error(ex);});}
        });
    }
    private void filtersForm(JSONArray cameras) {
        LinearLayout form=Ui.column(this);form.setPadding(24,8,24,8);
        List<String> ids=new ArrayList<>();ids.add("");ids.addAll(areas.keySet());
        List<String> names=new ArrayList<>();names.add("Semua area akses");names.addAll(areas.values());
        String[] ppes={"","no_helmet","no_vest","both"},detections={"","active","ended"},handling={"","new","accepted","in_progress","done"};
        Spinner area=field(form,"Area",names,Math.max(0,ids.indexOf(incidentFilters.get("area_id"))));
        List<String> cameraIds=new ArrayList<>(),cameraNames=new ArrayList<>();
        cameraIds.add("");cameraNames.add("Semua kamera");
        for(int n=0;n<cameras.length();n++) {
            JSONObject camera=cameras.optJSONObject(n);cameraIds.add(camera.optString("id"));
            cameraNames.add(camera.optString("name")+" • "+areas.getOrDefault(camera.optString("area_id"),"Area"));
        }
        Spinner camera=field(form,"Kamera",cameraNames,Math.max(0,cameraIds.indexOf(incidentFilters.getOrDefault("camera_id",""))));
        Spinner ppe=field(form,"Jenis",Arrays.asList("Semua","Tanpa helm","Tanpa rompi","Helm dan rompi"),Arrays.asList(ppes).indexOf(incidentFilters.getOrDefault("violation_type","")));
        Spinner det=field(form,"Deteksi",Arrays.asList("Semua","Aktif","Berakhir"),Arrays.asList(detections).indexOf(incidentFilters.getOrDefault("detection_status","")));
        Spinner hand=field(form,"Penanganan",Arrays.asList("Semua","Baru","Diterima","Ditangani","Selesai"),Arrays.asList(handling).indexOf(incidentFilters.getOrDefault("handling_status","")));
        Spinner date=field(form,"Tanggal mulai",Arrays.asList("Hari ini","7 hari terakhir","30 hari terakhir","Semua waktu"),filterPeriod);
        ScrollView scroll=new ScrollView(this);scroll.addView(form);
        new AlertDialog.Builder(this).setTitle("Filter insiden").setView(scroll).setNegativeButton("Batal",null)
                .setNeutralButton("Reset",(d,w)->{incidentFilters.clear();filterPeriod=3;load();})
                .setPositiveButton("Terapkan",(d,w)->{
                    incidentFilters.clear();
                    putFilter("area_id",ids.get(area.getSelectedItemPosition()));
                    putFilter("camera_id",cameraIds.get(camera.getSelectedItemPosition()));
                    putFilter("violation_type",ppes[ppe.getSelectedItemPosition()]);
                    putFilter("detection_status",detections[det.getSelectedItemPosition()]);
                    putFilter("handling_status",handling[hand.getSelectedItemPosition()]);
                    filterPeriod=date.getSelectedItemPosition();
                    if(filterPeriod<3) {
                        long[] range=range(date.getSelectedItemPosition());
                        incidentFilters.put("from",WireTime.utc(range[0]));incidentFilters.put("to",WireTime.utc(range[1]));
                    }load();
                }).show();
    }
    private void putFilter(String key,String value) {if(!value.isEmpty())incidentFilters.put(key,value);}
    private static long[] range(int period) {
        Calendar end=Calendar.getInstance();end.set(Calendar.HOUR_OF_DAY,0);end.set(Calendar.MINUTE,0);end.set(Calendar.SECOND,0);end.set(Calendar.MILLISECOND,0);end.add(Calendar.DAY_OF_MONTH,1);
        Calendar begin=(Calendar)end.clone();begin.add(Calendar.DAY_OF_MONTH,period==0?-1:period==1?-7:-30);
        return new long[]{begin.getTimeInMillis(),end.getTimeInMillis()};
    }
    private void loadIncident() {
        final String id=incidentId;
        String key="incident/"+id;if(!screenCache.containsKey(key)&&incidentCache.containsKey(id)){screenCache.put(key,incidentCache.get(id));cacheTimes.put(key,System.currentTimeMillis());}
        network(key,()->api.get("/api/v1/incidents/"+id,null),this::incident);
    }
    private void incident(JSONObject i) throws Exception {
        String id=i.getString("id");final int ticket=generation;
        Ui.button(this,body,"Kembali",v->{if(detail)finish();else{incidentId=null;load();}});
        Ui.title(this,body,ppe(i.getString("violation_type")));
        Ui.hint(this,body,i.getString("area_name")+" • "+i.getString("camera_name")+"\n"+id);
        Ui.hint(this,body,"Mulai: "+WireTime.display(i.getString("started_at")));
        Ui.text(this,body,"Deteksi: "+status(i.getString("detection_status"))+" • monitoring: "+status(i.getString("monitoring_status")),15,Ui.RED,true);
        Ui.text(this,body,"Penanganan: "+status(i.getString("handling_status")),17,Ui.INK,true);
        Ui.hint(this,body,"Selesai ditangani tidak mengakhiri deteksi. Jenis pelanggaran dapat berasal dari beberapa orang pada kejadian yang sama.");
        if(!i.isNull("ended_at"))Ui.hint(this,body,"Berakhir: "+WireTime.display(i.getString("ended_at"))+" • "+i.optString("end_reason"));
        JSONObject evidence=i.optJSONObject("primary_evidence");
        if(evidence!=null&&"available".equals(i.optString("evidence_status"))) {
            ImageView picture=new ImageView(this);picture.setAdjustViewBounds(true);picture.setContentDescription("Foto bukti insiden");body.addView(picture,Math.min(2,body.getChildCount()));
            TextView status=Ui.text(this,body,"Foto bukti",13,Ui.MUTED,false);
            Ui.hint(this,body,"Waktu gambar: "+WireTime.display(evidence.getString("captured_at"))+
                    "\nPencocokan: "+("exact_frame".equals(evidence.getString("match_quality"))?"Frame sesuai deteksi":"Frame terdekat dengan waktu deteksi"));
            picture.setMinimumHeight(Ui.dp(this,220));picture.setBackground(Ui.background(Ui.BG,16,this));
            if(images!=null)images.load(evidence,picture,status,()->ticket==generation&&!isDestroyed());
        } else Ui.hint(this,body,"Foto bukti: "+i.optString("evidence_status","unavailable"));
        boolean admin="admin".equals(me.optString("role")),pic="pic".equals(me.optString("role"));
        String assignee=i.isNull("assignee_id")?"":i.getString("assignee_id");
        String current=i.getString("handling_status");
        boolean canHandle=admin||(pic&&("new".equals(current)||assignee.equals(me.optString("id"))));
        if(canHandle) {
            String target="new".equals(current)?"accepted":"accepted".equals(current)?"in_progress":"in_progress".equals(current)?"done":admin?"accepted":null;
            if(target!=null)Ui.button(this,body,("done".equals(current)?"Buka ulang":"Ubah penanganan")+": "+status(target),
                    v->noteDialogForIncident("Penanganan: "+status(target),"PATCH","/api/v1/incidents/"+id+"/handling",i.optInt("version"),target,i.optString("area_id")));
        }
        if(admin||pic) {
            Ui.button(this,body,"Tambahkan catatan",v->noteDialog("Catatan PIC","POST","/api/v1/incidents/"+id+"/notes",0,null));
            Ui.button(this,body,"Laporkan dugaan salah deteksi",v->noteDialog("Alasan dugaan salah deteksi","POST","/api/v1/incidents/"+id+"/false-positive-reports",0,null));
        }
        Ui.hint(this,body,"Kontrol buzzer tidak tersedia pada versi API ini.");
        Ui.text(this,body,"\nRiwayat",18,Ui.INK,true);
        LinearLayout timeline=Ui.column(this);body.addView(timeline);
        Ui.text(this,body,"\nPengiriman WhatsApp",18,Ui.INK,true);
        LinearLayout notifications=Ui.column(this);body.addView(notifications);
        loadIncidentSupplements(id,ticket,timeline,notifications);
    }
    private void noteDialogForIncident(String title,String method,String path,int version,String target,String area) {
        if(!requireConnection())return;
        if(!"admin".equals(me.optString("role"))||!"accepted".equals(target)) {
            noteDialog(title,method,path,version,target);return;
        }
        worker.execute(()->{
            try {
                JSONArray users=AdminUi.picChoices(api,area);
                runOnUiThread(()->{
                    if(isDestroyed())return;
                    if(users.length()==0) {
                        new AlertDialog.Builder(this).setTitle("PIC belum tersedia")
                            .setMessage("Tambahkan penugasan PIC aktif pada area insiden sebelum menerima atau membuka ulang.")
                            .setPositiveButton("Tutup",null).show();
                    } else noteDialogForm(title,method,path,version,target,users);
                });
            } catch(Exception ex) {runOnUiThread(()->{if(!isDestroyed())error(ex);});}
        });
    }
    private void noteDialog(String title,String method,String path,int version,String target) {
        noteDialogForm(title,method,path,version,target,new JSONArray());
    }
    private void noteDialogForm(String title,String method,String path,int version,String target,JSONArray assignees) {
        if(!requireConnection())return;
        EditText text=new EditText(this);text.setMinLines(2);text.setMaxLines(6);
        text.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(2000)});
        text.setInputType(android.text.InputType.TYPE_CLASS_TEXT|android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        LinearLayout form=Ui.column(this);form.setPadding(32,8,32,8);form.addView(text);
        Spinner assignee=null;
        if(assignees.length()>0) {
            List<String> names=new ArrayList<>();
            for(int n=0;n<assignees.length();n++)names.add(assignees.optJSONObject(n).optString("display_name"));
            assignee=field(form,"PIC penanggung jawab",names,0);
        }
        final Spinner assigneeChoice=assignee;
        Ui.hint(this,form,"Simpan setelah layanan mengonfirmasi. Konflik versi memerlukan pemeriksaan ulang.");
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle(title).setView(form).setNegativeButton("Batal",null).setPositiveButton("Simpan",null).create();
        dialog.setOnShowListener(d->dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            String note=text.getText().toString().trim();boolean report=path.endsWith("false-positive-reports");
            if(note.length()<(report?10:1)) {text.setError(report?"Isi alasan minimal 10 karakter.":"Isi catatan.");return;}
            JSONObject payload=target!=null?ApiClient.json("status",target,"expected_version",version,"note",note):
                    ApiClient.json(report?"reason":"text",note);
            if(assigneeChoice!=null) {
                try {payload.put("assignee_id",assignees.getJSONObject(assigneeChoice.getSelectedItemPosition()).getString("id"));}
                catch(JSONException ex) {text.setError("Pilih PIC penanggung jawab.");return;}
            }
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(false);
            worker.execute(()->{
                try {api.mutate(method,path,payload);runOnUiThread(()->{
                    if(isDestroyed())return;dialog.dismiss();screenCache.clear();incidentCache.clear();repository.invalidatePages();Toast.makeText(this,"Perubahan dikonfirmasi layanan.",Toast.LENGTH_LONG).show();load();
                });} catch(Exception ex) {runOnUiThread(()->{
                    if(isDestroyed())return;
                    dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(true);
                    if(ex instanceof ApiClient.Failure&&Arrays.asList(401,403,404).contains(((ApiClient.Failure)ex).status)) {
                        dialog.dismiss();error(ex);
                    } else if(ex instanceof ApiClient.Failure&&((ApiClient.Failure)ex).status==409) {
                        dialog.dismiss();new AlertDialog.Builder(this).setTitle("Periksa data terbaru")
                                .setMessage(ex.getMessage()+" Aksi tidak diulang otomatis.").setPositiveButton("Muat ulang",(a,b)->load()).show();
                    } else text.setError(ex.getMessage());
                });}
            });
        }));dialog.show();
    }
    private boolean currentIncident(String id,int ticket) {
        return !isDestroyed()&&ticket==generation&&id.equals(incidentId);
    }
    private void loadIncidentSupplements(String id,int ticket,LinearLayout timeline,LinearLayout notifications) {
        loadIncidentSupplement(id,ticket,timeline,false);
        loadIncidentSupplement(id,ticket,notifications,true);
    }
    private void loadIncidentSupplement(String id,int ticket,LinearLayout target,boolean notificationPage) {
        final String path="/api/v1/incidents/"+id+(notificationPage?"/notifications":"/timeline");
        final boolean[] fresh={false};
        repository.read(path,()->currentIncident(id,ticket)&&!fresh[0]&&target.isAttachedToWindow(),entry->{
            if(entry==null)return;target.removeAllViews();
            try{Ui.hint(this,target,"Data tersimpan · "+cacheTime(entry.at));
                if(notificationPage)appendNotifications(entry.value,id,target,ticket);else appendTimeline(entry.value,id,target,ticket);
            }catch(Exception ignored){}
        });
        worker.execute(()->{
            try {
                JSONObject page=api.get(path,Collections.singletonMap("limit","20"));
                repository.save(path,page);
                runOnUiThread(()->{
                    if(!currentIncident(id,ticket))return;fresh[0]=true;target.removeAllViews();
                    try {if(notificationPage)appendNotifications(page,id,target,ticket);else appendTimeline(page,id,target,ticket);}
                    catch(Exception ex){error(ex);}
                });
            } catch(Exception ex) {
                runOnUiThread(()->{
                    if(!currentIncident(id,ticket))return;
                    if(ex instanceof ApiClient.Failure&&((ApiClient.Failure)ex).status==401) {error(ex);return;}
                    if(ex instanceof ApiClient.Failure&&Arrays.asList(403,404).contains(((ApiClient.Failure)ex).status)){fresh[0]=true;error(ex);return;}
                    if(target.getChildCount()==1)target.removeAllViews();
                    Ui.hint(this,target,notificationPage?"Status pengiriman belum dapat dimuat.":"Riwayat belum dapat dimuat.");
                    Ui.button(this,target,"Coba lagi",v->loadIncidentSupplement(id,ticket,target,notificationPage));
                });
            }
        });
    }
    private void appendTimeline(JSONObject page,String id,LinearLayout target,int ticket) throws Exception {
        JSONArray data=page.getJSONArray("data");
        for(int n=0;n<data.length();n++) {
            JSONObject event=data.getJSONObject(n);LinearLayout card=Ui.card(this,target);
            Ui.text(this,card,event.optString("action"),15,Ui.INK,true);
            Ui.hint(this,card,WireTime.display(event.optString("recorded_at"))+" • "+event.optString("actor_type"));
            JSONObject detail=event.optJSONObject("detail");
            if(detail!=null) {String note=detail.optString("text",detail.optString("note",detail.optString("reason","")));if(!note.isEmpty())Ui.hint(this,card,note);}
        }
        String cursor=cursor(page);
        if(cursor!=null)Ui.button(this,target,"Riwayat berikutnya",v->{
            worker.execute(()->{
                try {JSONObject next=api.get("/api/v1/incidents/"+id+"/timeline",Collections.singletonMap("cursor",cursor));
                    runOnUiThread(()->{if(!currentIncident(id,ticket))return;try{appendTimeline(next,id,target,ticket);}catch(Exception ex){error(ex);}});
                }catch(Exception ex){runOnUiThread(()->error(ex));}
            });
            v.setEnabled(false);
        });
    }
    private void appendNotifications(JSONObject page,String id,LinearLayout target,int ticket) throws Exception {
        JSONArray data=page.getJSONArray("data");
        if(data.length()==0)Ui.hint(this,target,"Belum ada pekerjaan pengiriman WhatsApp.");
        for(int n=0;n<data.length();n++) {
            JSONObject item=data.getJSONObject(n);LinearLayout card=Ui.card(this,target);
            Ui.text(this,card,item.optString("status")+" • "+item.optString("target_masked"),15,Ui.INK,true);
            Ui.hint(this,card,"Percobaan: "+item.optInt("attempts")+"\n"+
                    ("accepted".equals(item.optString("status"))?"Diterima GOWA; belum membuktikan pesan sampai atau dibaca.":item.optString("last_error_code","")));
        }
        String cursor=cursor(page);
        if(cursor!=null)Ui.button(this,target,"Pengiriman berikutnya",v->{
            worker.execute(()->{try{JSONObject next=api.get("/api/v1/incidents/"+id+"/notifications",Collections.singletonMap("cursor",cursor));
                runOnUiThread(()->{if(!currentIncident(id,ticket))return;try{appendNotifications(next,id,target,ticket);}catch(Exception ex){error(ex);}});
            }catch(Exception ex){runOnUiThread(()->error(ex));}});v.setEnabled(false);
        });
    }
    private void loadCamera() {
        final String id=cameraId;final int ticket=++generation;stopPreview();body.removeAllViews();
        JSONObject known=cameraCache.get(id);
        Ui.button(this,body,"Kembali ke kamera",v->{if(detail)finish();else{cameraId=null;load();}});
        TextView title=Ui.text(this,body,known==null?"Monitoring kamera":known.optString("name"),26,Ui.INK,true);
        TextView cameraState=Ui.text(this,body,known==null?"Memeriksa kondisi kamera…":cameraStatus(known)+" · memperbarui…",13,Ui.MUTED,false);
        FrameLayout viewport=new FrameLayout(this);viewport.setBackgroundColor(0xff23272d);body.addView(viewport,new LinearLayout.LayoutParams(-1,Ui.dp(this,260)));
        androidx.media3.ui.PlayerView player=(androidx.media3.ui.PlayerView)getLayoutInflater().inflate(R.layout.view_live_player,viewport,false);player.setVisibility(View.GONE);viewport.addView(player);
        previewImage=new ImageView(this);previewImage.setScaleType(ImageView.ScaleType.FIT_CENTER);previewImage.setContentDescription("Live kamera");viewport.addView(previewImage,new FrameLayout.LayoutParams(-1,-1));
        ImageView poster=new ImageView(this);poster.setScaleType(ImageView.ScaleType.FIT_CENTER);poster.setBackgroundColor(0xff23272d);poster.setVisibility(View.GONE);viewport.addView(poster,new FrameLayout.LayoutParams(-1,-1));
        TextView posterNote=new TextView(this);posterNote.setTextColor(0xffffffff);posterNote.setTextSize(12);posterNote.setTypeface(android.graphics.Typeface.DEFAULT,android.graphics.Typeface.BOLD);posterNote.setBackgroundColor(0xcc23272d);posterNote.setPadding(Ui.dp(this,10),Ui.dp(this,7),Ui.dp(this,10),Ui.dp(this,7));posterNote.setVisibility(View.GONE);viewport.addView(posterNote,new FrameLayout.LayoutParams(-1,-2,android.view.Gravity.BOTTOM));
        final boolean[] liveShown={false};
        liveReady=()->{if(!isDestroyed()&&ticket==generation&&id.equals(cameraId)&&!liveShown[0]){liveShown[0]=true;Motion.fadeOut(poster);Motion.fadeOut(posterNote);}};
        liveWaiting=()->{
            if(isDestroyed()||ticket!=generation||!id.equals(cameraId))return;liveShown[0]=false;
            if(lastFrames!=null)lastFrames.load(id,()->!isDestroyed()&&ticket==generation&&id.equals(cameraId)&&!liveShown[0],entry->{
                if(entry==null)return;poster.setImageBitmap(entry.bitmap);Motion.show(poster);
                String at=new java.text.SimpleDateFormat("dd MMM HH.mm.ss",new java.util.Locale("id","ID")).format(new java.util.Date(entry.at));
                posterNote.setText("Gambar tersimpan · "+at+" · menunggu live");Motion.show(posterNote);poster.setContentDescription("Gambar tersimpan kamera, terakhir ditampilkan "+at);
            });
        };
        previewStatus=Ui.text(this,body,"Menghubungkan live…",13,Ui.GREEN,true);
        final android.widget.RadioGroup options=new android.widget.RadioGroup(this);options.setOrientation(LinearLayout.HORIZONTAL);
        android.widget.RadioButton h264=new android.widget.RadioButton(this);h264.setText("Video");h264.setTypeface(android.graphics.Typeface.DEFAULT,android.graphics.Typeface.BOLD);h264.setId(View.generateViewId());options.addView(h264);
        android.widget.RadioButton ws=new android.widget.RadioButton(this);ws.setText("Alternatif");ws.setTypeface(android.graphics.Typeface.DEFAULT,android.graphics.Typeface.BOLD);ws.setId(View.generateViewId());options.addView(ws);body.addView(options);
        TextView transportNote=Ui.text(this,body,"Mode otomatis. Pilih alternatif bila video sulit dibuka.",12,Ui.MUTED,false);
        options.setOnCheckedChangeListener((group,checked)->{
            if(liveCamera!=null){liveCamera.stop();liveCamera=null;}if(videoCamera!=null){videoCamera.stop();videoCamera=null;}liveWaiting.run();
            if(checked==h264.getId()){
                webSocketCameras.remove(id);previewImage.setVisibility(View.GONE);player.setVisibility(View.VISIBLE);
                transportNote.setText("Video · mode utama");
                if(visible)videoCamera=new VideoCamera(this,api,id,player,previewStatus,()->{
                    if(isDestroyed()||!visible||ticket!=generation||!id.equals(cameraId)||options.getCheckedRadioButtonId()!=h264.getId())return;
                    ws.setChecked(true);transportNote.setText("Video utama belum lancar · mode alternatif aktif.");
                },lastFrames,liveReady,liveWaiting);
            }else{
                webSocketCameras.add(id);player.setVisibility(View.GONE);previewImage.setVisibility(View.VISIBLE);
                transportNote.setText("Video · mode alternatif");if(visible)pollPreview();
            }
        });
        (webSocketCameras.contains(id)?ws:h264).setChecked(true);
        Ui.hint(this,body,"Gambar dan hasil deteksi dari SBX. Insiden dikonfirmasi oleh engine setelah pengamatan beberapa frame.");
        Ui.button(this,body,"Lihat insiden kamera ini  →",v->{startActivity(new Intent(this,ApiActivity.class).putExtra("filter_camera",id));if(detail)finish();});
        final boolean[] refreshed={false};
        repository.read("camera/"+id,()->!isDestroyed()&&ticket==generation&&!refreshed[0],entry->{if(entry!=null){cameraCache.put(id,entry.value);title.setText(entry.value.optString("name"));cameraState.setText(cameraStatus(entry.value)+" · data tersimpan");}});
        Motion.enter(body);
        worker.execute(()->{try{JSONObject camera=api.get("/api/v1/cameras/"+id,null);repository.save("camera/"+id,camera);runOnUiThread(()->{if(isDestroyed()||ticket!=generation||!id.equals(cameraId))return;refreshed[0]=true;cameraCache.put(id,camera);title.setText(camera.optString("name"));cameraState.setText(cameraStatus(camera));banner.setText("Diperbarui "+shortTime(System.currentTimeMillis()));});}catch(Exception ex){runOnUiThread(()->{if(ticket==generation){if(ex instanceof ApiClient.Failure&&Arrays.asList(401,403,404).contains(((ApiClient.Failure)ex).status)){refreshed[0]=true;error(ex);}else cameraState.setText("Status belum diperbarui · "+ex.getMessage());}});}});
    }
    private String cameraStatus(JSONObject camera){return areas.getOrDefault(camera.optString("area_id"),"Area")+" · "+status(camera.optString("connectivity"))+" · "+status(camera.optString("monitoring"));}
    private void pollPreview(){if(!visible||cameraId==null||previewImage==null||liveCamera!=null||videoCamera!=null)return;liveCamera=new LiveCamera(api,cameraId,previewImage,previewStatus,lastFrames,liveReady,liveWaiting);}
    private void stopPreview(){
        if(liveCamera!=null){liveCamera.stop();liveCamera=null;}
        if(videoCamera!=null){videoCamera.stop();videoCamera=null;}
        // Refresh timer belongs to the activity lifecycle, not the live preview.
        cached=null;previewBusy=false;previewImage=null;previewStatus=null;liveReady=()->{};liveWaiting=()->{};
    }
    private void loadReport() {
        long[] range=range(period);Map<String,String> query=new LinkedHashMap<>();
        query.put("from",WireTime.utc(range[0]));query.put("to",WireTime.utc(range[1]));query.put("timezone",TimeZone.getDefault().getID());
        network(()->api.get("/api/v1/reports/incidents",query),report->{
            Ui.title(this,body,"Rekap insiden");
            Ui.hint(this,body,WireTime.display(report.optString("from"))+" sampai "+WireTime.display(report.optString("to"))+
                    "\nZona waktu: "+report.optString("timezone"));
            Ui.button(this,body,"Ubah rentang",v->new AlertDialog.Builder(this).setTitle("Rentang laporan")
                    .setItems(new String[]{"Hari ini","7 hari terakhir","30 hari terakhir"},(d,n)->{period=n;load();}).show());
            metric("Insiden unik",report.optInt("total_incidents"),Ui.INK);
            JSONArray data=report.getJSONArray("rows");
            for(int n=0;n<data.length();n++) {JSONObject row=data.getJSONObject(n);LinearLayout card=Ui.card(this,body);
                Ui.text(this,card,row.optString("area_name")+" • "+row.optString("date"),16,Ui.INK,true);
                Ui.hint(this,card,ppe(row.optString("violation_type"))+": "+row.optInt("incidents")+" insiden");
            }
            Ui.hint(this,body,"Kategori both dihitung sekali. Ketiadaan insiden tidak membuktikan semua orang patuh.");
        });
    }
    private void loadProfile() {
        network(()->api.get("/api/v1/me",null),user->{
            Ui.title(this,body,user.optString("display_name"));
            Ui.hint(this,body,"Hak akses: "+user.optString("role")+"\nNama akun: "+user.optString("username"));
            Ui.hint(this,body,"Pengiriman WhatsApp ditangani layanan backend; status pengiriman terlihat pada detail insiden.");
            if("admin".equals(me.optString("role"))) {
                Ui.button(this,body,"Pengguna, area, dan penugasan",v->{if(requireConnection())AdminUi.open(this,api,worker,()->{repository.invalidatePages();screenCache.clear();initialize();load();});});
                for(Map.Entry<String,String> area:areas.entrySet())
                    Ui.button(this,body,"WhatsApp • "+area.getValue(),v->{if(requireConnection())AdminUi.notifications(this,api,worker,area.getKey(),area.getValue());});
            }
            Ui.button(this,body,"Keluar",v->logout());
        });
    }
    private boolean requireConnection(){
        if(sessionValidated)return true;
        Toast.makeText(this,"Tunggu verifikasi koneksi dan hak akses. Data tersimpan dapat dibaca dahulu.",Toast.LENGTH_LONG).show();initialize();return false;
    }
    private void logout() {
        new AlertDialog.Builder(this).setTitle("Keluar dari SafeGuard?").setNegativeButton("Batal",null)
                .setPositiveButton("Keluar",(d,w)->worker.execute(()->{
                    String message="Sesi dicabut oleh layanan.";
                    try{api.logout();}catch(IOException ex){message="Sesi di perangkat dibersihkan; pencabutan sesi server belum dapat dipastikan.";}
                    final String text=message;runOnUiThread(()->{Toast.makeText(this,text,Toast.LENGTH_LONG).show();login();});
                })).show();
    }
}
