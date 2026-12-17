package com.example.monitoringsafeguard;

import android.content.Intent;
import android.graphics.BitmapFactory;
import android.os.*;
import android.util.LruCache;
import android.view.View;
import android.widget.*;
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.app.*;
import androidx.core.graphics.Insets;
import androidx.core.view.*;
import com.example.monitoringsafeguard.api.*;
import com.example.monitoringsafeguard.ui.Ui;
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
    private final LinkedHashMap<String,JSONObject> screenCache=new LinkedHashMap<>();
    private final LinkedHashMap<String,JSONObject> cameraCache=new LinkedHashMap<>();
    private final LinkedHashMap<String,JSONObject> incidentCache=new LinkedHashMap<>();
    private final Map<String,Long> cacheTimes=new HashMap<>();
    private ImageView previewImage;
    private TextView previewStatus;
    private ApiClient.Picture cached;
    private interface Loaded { void accept(JSONObject value) throws Exception; }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if(!Backend.hasSession(this)) { login();return; }
        api=Backend.client(this);setContentView(R.layout.activity_main);
        body=findViewById(R.id.content_body);banner=findViewById(R.id.mode_banner);
        banner.setText("Menghubungkan pemantauan…");
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.main),(v,insets)->{
            Insets bars=insets.getInsets(WindowInsetsCompat.Type.systemBars());v.setPadding(bars.left,bars.top,bars.right,bars.bottom);return insets;
        });
        MaterialToolbar toolbar=findViewById(R.id.toolbar);
        toolbar.setNavigationIcon(R.drawable.ic_refresh);toolbar.setNavigationIconTint(Ui.PRIMARY);
        toolbar.setNavigationContentDescription("Muat ulang data");toolbar.setNavigationOnClickListener(v->initialize());
        nav=findViewById(R.id.bottom_navigation);
        nav.setOnItemSelectedListener(item->{ section=item.getItemId();incidentId=null;cameraId=null;load();return true; });
        if(state!=null) {section=state.getInt("section",R.id.nav_home);incidentId=state.getString("incident");cameraId=state.getString("camera");}
        int restored=section;String restoredIncident=incidentId,restoredCamera=cameraId;
        nav.setSelectedItemId(restored);incidentId=restoredIncident;cameraId=restoredCamera;
        initialize();
        getOnBackPressedDispatcher().addCallback(this,new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                if(incidentId!=null||cameraId!=null) {incidentId=null;cameraId=null;load();}
                else if(section!=R.id.nav_home)nav.setSelectedItemId(R.id.nav_home);
                else {setEnabled(false);getOnBackPressedDispatcher().onBackPressed();}
            }
        });
    }
    private void initialize() {
        if(initializing)return;initializing=true;
        network(()->{
            JSONObject user=api.get("/api/v1/me",null);
            if(!user.optBoolean("active"))throw new ApiClient.Failure(401,"UNAUTHENTICATED","Akun tidak aktif.","");
            JSONArray all=new JSONArray();String cursor=null;Set<String> seen=new HashSet<>();
            do {
                Map<String,String> q=new LinkedHashMap<>();q.put("limit","100");if(cursor!=null)q.put("cursor",cursor);
                JSONObject page=api.get("/api/v1/areas",q);JSONArray list=page.getJSONArray("data");
                for(int i=0;i<list.length();i++)all.put(list.getJSONObject(i));
                cursor=cursor(page);if(cursor!=null&&!seen.add(cursor))throw new IOException("Cursor area berulang.");
            } while(cursor!=null);
            return ApiClient.json("user",user,"areas",all);
        },value->{
            initializing=false;me=value.getJSONObject("user");areas.clear();JSONArray all=value.getJSONArray("areas");
            for(int i=0;i<all.length();i++) {JSONObject a=all.getJSONObject(i);areas.put(a.getString("id"),a.getString("name"));}
            header();load();
        });
    }
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);out.putInt("section",section);out.putString("incident",incidentId);out.putString("camera",cameraId);
    }
    @Override protected void onStart() {
        super.onStart();visible=true;
        if(needsLogin) {login();return;}
        if(started) {if(me.optString("id").isEmpty())initialize();else load();}started=true;
    }
    @Override protected void onStop() {
        visible=false;initializing=false;generation++;stopPreview();super.onStop();
    }
    @Override protected void onDestroy() {worker.shutdownNow();evidenceCache.evictAll();if(images!=null)images.close();super.onDestroy();}
    private void header() {
        ((TextView)findViewById(R.id.tv_user_greeting)).setText("Halo, "+me.optString("display_name")+"  ·  "+me.optString("role").toUpperCase(java.util.Locale.ROOT));
        if(images==null)images=new ImageStore(this,api,me.optString("id"));
    }
    private void login() {
        needsLogin=true;if(images!=null)images.clear();screenCache.clear();cameraCache.clear();incidentCache.clear();if(api!=null)try{api.clearLocalSession();}catch(IOException ignored){}
        if(!visible&&started)return;
        startActivity(new Intent(this,LoginActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK|Intent.FLAG_ACTIVITY_CLEAR_TASK));finish();
    }
    private void error(Exception ex) {
        initializing=false;
        if(ex instanceof ApiClient.Failure) {
            ApiClient.Failure failure=(ApiClient.Failure)ex;
            if(failure.status==401) {login();return;}
        }
        if(!Backend.hasSession(this)) {login();return;}
        stopPreview();body.removeAllViews();
        Ui.title(this,body,"Data belum dapat dimuat");
        Ui.hint(this,body,ex.getMessage()==null?"Periksa koneksi ke layanan SafeGuard.":ex.getMessage());
        if(ex instanceof ApiClient.Failure)Ui.hint(this,body,"Kode: "+((ApiClient.Failure)ex).code);
        Ui.hint(this,body,"Data lama tidak ditampilkan sebagai keadaan terbaru.");
        Ui.button(this,body,"Coba muat ulang",v->load());
        Ui.button(this,body,"Keluar dari perangkat",v->logout());
    }
    private void network(Callable<JSONObject> job,Loaded loaded) {
        String key=initializing?"":section+"/"+String.valueOf(incidentId)+"/"+period+"/"+new TreeMap<>(incidentFilters);
        network(key,job,loaded);
    }
    private void network(String key,Callable<JSONObject> job,Loaded loaded) {
        int ticket=++generation;stopPreview();body.removeAllViews();
        JSONObject cached=key.isEmpty()?null:screenCache.get(key);
        final boolean showingCache=cached!=null;
        if(showingCache){
            try{loaded.accept(new JSONObject(cached.toString()));banner.setText("Data tersimpan · diperbarui "+shortTime(cacheTimes.getOrDefault(key,0L))+" · menyegarkan…");}
            catch(Exception ex){screenCache.remove(key);body.removeAllViews();loading();}
        }else{banner.setText("Mengambil pembaruan…");loading();}
        worker.execute(()->{
            try {JSONObject value=job.call();runOnUiThread(()->{
                if(isDestroyed()||ticket!=generation)return;
                if(!key.isEmpty()){screenCache.put(key,value);cacheTimes.put(key,System.currentTimeMillis());while(screenCache.size()>30)screenCache.remove(screenCache.keySet().iterator().next());}
                body.removeAllViews();
                try {loaded.accept(value);banner.setText("Diperbarui "+shortTime(System.currentTimeMillis()));} catch(Exception ex){error(ex);}
            });} catch(Exception ex) {runOnUiThread(()->{if(!isDestroyed()&&ticket==generation){
                if(ex instanceof ApiClient.Failure&&((ApiClient.Failure)ex).status==401)error(ex);
                else if(showingCache)banner.setText("Koneksi terputus · data tersimpan, belum diperbarui");
                else error(ex);
            }});}
        });
    }
    private static String shortTime(long at){return new java.text.SimpleDateFormat("HH.mm",java.util.Locale.ROOT).format(new java.util.Date(at));}
    private void loading(){
        Ui.title(this,body,"Menyiapkan pemantauan");Ui.hint(this,body,"Mengambil kondisi terbaru dari area kamu.");
        for(int n=0;n<3;n++){LinearLayout c=Ui.card(this,body);Ui.text(this,c,"• • •",22,Ui.LINE,true);Ui.hint(this,c,"Memuat…");}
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
        LinearLayout hero=Ui.card(this,body);hero.setBackground(Ui.background(Ui.PRIMARY,18,this));
        Ui.text(this,hero,"SAFEGUARD  /  PEMANTAUAN APD",11,Ui.LIME,true);
        Ui.text(this,hero,d.optInt("cameras_online")+" kamera online",30,android.graphics.Color.WHITE,true);
        Ui.text(this,hero,areas.size()==1?Ui.join(areas.values()):areas.size()+" area terdaftar",13,0xffd4e4d4,false);
        Ui.title(this,body,"\nKondisi hari ini");
        LinearLayout row=Ui.row(this,body);metricTile(row,"Insiden hari ini",d.optInt("incidents_today"),Ui.INK);metricTile(row,"Masih aktif",d.optInt("incidents_active"),Ui.RED);
        row=Ui.row(this,body);metricTile(row,"Kamera offline",d.optInt("cameras_offline"),Ui.AMBER);metricTile(row,"Belum terpantau",d.optInt("monitoring_unavailable"),Ui.MUTED);
        Ui.title(this,body,"\nAkses cepat");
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
        Map<String,String> query=new LinkedHashMap<>(incidents?incidentFilters:Collections.emptyMap());
        query.put("limit","20");if(!incidents)query.put("enabled","true");if(cursor!=null)query.put("cursor",cursor);
        network(path+"/"+new TreeMap<>(query),()->api.get(path,query),page->{
            if(cursor==null){rows.clear();cursors.clear();}
            JSONArray data=page.getJSONArray("data");
            for(int i=0;i<data.length();i++) {JSONObject row=data.getJSONObject(i);rows.put(row.getString("id"),row);}
            nextCursor=cursor(page);
            if(nextCursor!=null&&!cursors.add(nextCursor))throw new IOException("Cursor halaman berulang.");
            Ui.title(this,body,incidents?"Daftar insiden":"Kamera");
            if(incidents)Ui.button(this,body,"Filter tanggal, area, APD, dan status",v->filters());
            Ui.hint(this,body,rows.size()+(incidents?" kejadian":" kamera terdaftar")+(nextCursor!=null?" · geser untuk memuat lainnya":""));
            for(JSONObject row:rows.values()) {
                LinearLayout card=Ui.card(this,body);
                if(incidents) {
                    incidentCache.put(row.optString("id"),row);
                    final int cardTicket=generation;
                    JSONObject ev=row.optJSONObject("primary_evidence");
                    if(ev!=null&&images!=null){ImageView thumbnail=new ImageView(this);thumbnail.setScaleType(ImageView.ScaleType.CENTER_CROP);thumbnail.setLayoutParams(new LinearLayout.LayoutParams(-1,Ui.dp(this,142)));thumbnail.setBackground(Ui.background(Ui.BG,12,this));card.addView(thumbnail);images.load(ev,thumbnail,null,()->cardTicket==generation&&!isDestroyed());}
                    Ui.text(this,card,ppe(row.optString("violation_type")),18,Ui.INK,true);
                    Ui.hint(this,card,row.optString("area_name")+" • "+row.optString("camera_name")+"\n"+WireTime.display(row.optString("started_at")));
                    Ui.text(this,card,"Deteksi: "+status(row.optString("detection_status"))+" • monitoring: "+status(row.optString("monitoring_status")),14,Ui.RED,true);
                    Ui.chip(this,card,status(row.optString("handling_status")),"done".equals(row.optString("handling_status"))?Ui.GREEN:Ui.AMBER);
                    Ui.button(this,card,"Detail insiden",v->{incidentId=row.optString("id");load();});
                } else {
                    cameraCache.put(row.optString("id"),row);
                    Ui.chip(this,card,"online".equals(row.optString("connectivity"))?"● ONLINE":"○ OFFLINE","online".equals(row.optString("connectivity"))?Ui.GREEN:Ui.MUTED);
                    Ui.text(this,card,row.optString("name"),18,Ui.INK,true);
                    Ui.hint(this,card,areas.getOrDefault(row.optString("area_id"),"Area")+" • "+row.optString("source_camera_id"));
                    Ui.text(this,card,"Koneksi: "+status(row.optString("connectivity"))+" • monitoring: "+status(row.optString("monitoring")),14,Ui.INK,true);
                    Ui.hint(this,card,"FPS: "+(row.isNull("fps")?"Belum diketahui":row.optString("fps"))+
                            "\nTerakhir terlihat: "+WireTime.display(row.optString("last_seen_at"))+(row.optBoolean("is_stale")?" • data basi":""));
                    Ui.button(this,card,"Lihat kamera",v->{cameraId=row.optString("id");load();});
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
        Ui.button(this,body,"Kembali",v->{incidentId=null;load();});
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
            TextView status=Ui.text(this,body,"Memuat foto bukti…",13,Ui.MUTED,false);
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
        LinearLayout timeline=Ui.column(this);body.addView(timeline);Ui.hint(this,timeline,"Memuat riwayat…");
        Ui.text(this,body,"\nPengiriman WhatsApp",18,Ui.INK,true);
        LinearLayout notifications=Ui.column(this);body.addView(notifications);Ui.hint(this,notifications,"Memuat status pengiriman…");
        loadIncidentSupplements(id,ticket,timeline,notifications);
    }
    private void noteDialogForIncident(String title,String method,String path,int version,String target,String area) {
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
                    if(isDestroyed())return;dialog.dismiss();screenCache.clear();incidentCache.clear();Toast.makeText(this,"Perubahan dikonfirmasi layanan.",Toast.LENGTH_LONG).show();load();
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
        worker.execute(()->{
            try {
                String path="/api/v1/incidents/"+id+(notificationPage?"/notifications":"/timeline");
                JSONObject page=api.get(path,Collections.singletonMap("limit","20"));
                runOnUiThread(()->{
                    if(!currentIncident(id,ticket))return;target.removeAllViews();
                    try {if(notificationPage)appendNotifications(page,id,target,ticket);else appendTimeline(page,id,target,ticket);}
                    catch(Exception ex){error(ex);}
                });
            } catch(Exception ex) {
                runOnUiThread(()->{
                    if(!currentIncident(id,ticket))return;target.removeAllViews();
                    if(ex instanceof ApiClient.Failure&&((ApiClient.Failure)ex).status==401) {error(ex);return;}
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
        Ui.button(this,body,"Kembali ke kamera",v->{cameraId=null;load();});
        TextView title=Ui.text(this,body,known==null?"Monitoring kamera":known.optString("name"),26,Ui.INK,true);
        TextView cameraState=Ui.text(this,body,known==null?"Memeriksa kondisi kamera…":cameraStatus(known)+" · memperbarui…",13,Ui.MUTED,false);
        previewImage=new ImageView(this);previewImage.setAdjustViewBounds(true);previewImage.setMinimumHeight(Ui.dp(this,230));previewImage.setBackgroundColor(0xff10261d);previewImage.setContentDescription("Live kamera");body.addView(previewImage);
        androidx.media3.ui.PlayerView player=new androidx.media3.ui.PlayerView(this);player.setLayoutParams(new LinearLayout.LayoutParams(-1,Ui.dp(this,260)));player.setVisibility(View.GONE);body.addView(player);
        previewStatus=Ui.text(this,body,"Menghubungkan live…",13,Ui.GREEN,true);
        final android.widget.RadioGroup options=new android.widget.RadioGroup(this);options.setOrientation(LinearLayout.HORIZONTAL);
        android.widget.RadioButton h264=new android.widget.RadioButton(this);h264.setText("Video H.264");h264.setId(View.generateViewId());options.addView(h264);
        android.widget.RadioButton ws=new android.widget.RadioButton(this);ws.setText("Cadangan WebSocket");ws.setId(View.generateViewId());options.addView(ws);body.addView(options);
        TextView transportNote=Ui.text(this,body,"Video H.264 dipilih otomatis. Jalur cadangan tersedia bila video sulit dibuka.",12,Ui.MUTED,false);
        options.setOnCheckedChangeListener((group,checked)->{
            if(liveCamera!=null){liveCamera.stop();liveCamera=null;}if(videoCamera!=null){videoCamera.stop();videoCamera=null;}
            if(checked==h264.getId()){
                webSocketCameras.remove(id);previewImage.setVisibility(View.GONE);player.setVisibility(View.VISIBLE);
                transportNote.setText("Video H.264 · jalur utama");
                if(visible)videoCamera=new VideoCamera(this,api,id,player,previewStatus,()->{
                    if(isDestroyed()||!visible||ticket!=generation||!id.equals(cameraId)||options.getCheckedRadioButtonId()!=h264.getId())return;
                    ws.setChecked(true);transportNote.setText("Video H.264 belum tersedia atau tersendat · memakai cadangan WebSocket. Kamu bisa mencoba video lagi.");
                });
            }else{
                webSocketCameras.add(id);player.setVisibility(View.GONE);previewImage.setVisibility(View.VISIBLE);
                transportNote.setText("WebSocket · jalur cadangan");if(visible)pollPreview();
            }
        });
        (webSocketCameras.contains(id)?ws:h264).setChecked(true);
        Ui.hint(this,body,"Gambar dan hasil deteksi dari SBX. Insiden dikonfirmasi oleh engine setelah pengamatan beberapa frame.");
        Ui.button(this,body,"Lihat insiden kamera ini  →",v->{incidentFilters.clear();incidentFilters.put("camera_id",id);cameraId=null;nav.setSelectedItemId(R.id.nav_incidents);});
        worker.execute(()->{try{JSONObject camera=api.get("/api/v1/cameras/"+id,null);runOnUiThread(()->{if(isDestroyed()||ticket!=generation||!id.equals(cameraId))return;cameraCache.put(id,camera);title.setText(camera.optString("name"));cameraState.setText(cameraStatus(camera));banner.setText("Diperbarui "+shortTime(System.currentTimeMillis()));});}catch(Exception ex){runOnUiThread(()->{if(ticket==generation)cameraState.setText("Status belum diperbarui · "+ex.getMessage());});}});
    }
    private String cameraStatus(JSONObject camera){return areas.getOrDefault(camera.optString("area_id"),"Area")+" · "+status(camera.optString("connectivity"))+" · "+status(camera.optString("monitoring"));}
    private void pollPreview(){if(!visible||cameraId==null||previewImage==null||liveCamera!=null||videoCamera!=null)return;liveCamera=new LiveCamera(api,cameraId,previewImage,previewStatus);}
    private void stopPreview(){
        if(liveCamera!=null){liveCamera.stop();liveCamera=null;}
        if(videoCamera!=null){videoCamera.stop();videoCamera=null;}
        handler.removeCallbacksAndMessages(null);
        cached=null;previewBusy=false;previewImage=null;previewStatus=null;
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
            me=user;header();Ui.title(this,body,user.optString("display_name"));
            Ui.hint(this,body,"Hak akses: "+user.optString("role")+"\nNama akun: "+user.optString("username"));
            Ui.hint(this,body,"Pengiriman WhatsApp ditangani layanan backend; status pengiriman terlihat pada detail insiden.");
            if("admin".equals(user.optString("role"))) {
                Ui.button(this,body,"Pengguna, area, dan penugasan",v->AdminUi.open(this,api,worker,()->initialize()));
                for(Map.Entry<String,String> area:areas.entrySet())
                    Ui.button(this,body,"WhatsApp • "+area.getValue(),v->AdminUi.notifications(this,api,worker,area.getKey(),area.getValue()));
            }
            Ui.button(this,body,"Keluar",v->logout());
        });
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
