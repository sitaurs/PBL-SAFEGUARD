package com.example.monitoringsafeguard;
import android.graphics.*;
import android.os.*;
import android.widget.*;
import com.example.monitoringsafeguard.api.ApiClient;
import okhttp3.*;
import okio.ByteString;
import org.json.*;
import java.io.IOException;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

/** Continuous SBX frames; ACK after display prevents a slow phone accumulating video. */
final class LiveCamera {
    private final ApiClient api;
    private final String id;
    private final ImageView image;
    private final TextView status;
    private final LastFrameStore stored;
    private final Runnable onFrame,onWaiting;
    private Bitmap lastBitmap;
    private long lastWall,lastSnapshot;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final ExecutorService connector=Executors.newSingleThreadExecutor();
    private volatile boolean stopped;
    private volatile WebSocket socket;
    private long lastFrame, windowStart;
    private long connectionAt;
    private int frames,retries;
    private boolean firstConnection=true,waitingShown;
    private final Runnable reconnect=this::connect;
    private final Runnable watchdog=new Runnable(){public void run(){
        if(stopped)return;
        if(lastFrame==0||SystemClock.elapsedRealtime()-lastFrame>4000){if(!waitingShown){if(stored!=null&&lastBitmap!=null)stored.remember(id,lastBitmap,lastWall);onWaiting.run();waitingShown=true;}status.setText("Menunggu gambar terbaru…");if(SystemClock.elapsedRealtime()-Math.max(lastFrame,connectionAt)>8000&&socket!=null){socket.cancel();retry(socket);}}
        ui.postDelayed(this,1000);
    }};
    LiveCamera(ApiClient api,String id,ImageView image,TextView status,LastFrameStore stored,Runnable onFrame,Runnable onWaiting){
        this.api=api;this.id=id;this.image=image;this.status=status;this.stored=stored;this.onFrame=onFrame;this.onWaiting=onWaiting;ui.post(watchdog);connect();
    }
    private void connect(){
        if(stopped)return;
        boolean refreshSession=!firstConnection;firstConnection=false;
        connectionAt=SystemClock.elapsedRealtime();windowStart=0;frames=0;status.setText("Menghubungkan live…");
        connector.execute(()->{try{
            WebSocket ws=api.openLive(id,new WebSocketListener(){
                @Override public void onOpen(WebSocket ws,Response response){
                    if(stopped){ws.cancel();return;}socket=ws;
                    ui.post(()->{if(!stopped)status.setText("Live SBX tersambung, menunggu frame…");});
                }
                @Override public void onMessage(WebSocket ws,ByteString message){
                    if(stopped){ws.cancel();return;}
                    long arrived=SystemClock.elapsedRealtime();
                    try{
                        byte[] packet=message.toByteArray();
                        if(packet.length<8||packet.length>2097152)throw new IOException("Ukuran frame tidak valid.");
                        int n=ByteBuffer.wrap(packet,0,4).order(ByteOrder.LITTLE_ENDIAN).getInt();
                        if(n<=0||n>131072||n+8>packet.length)throw new IOException("Metadata tidak valid.");
                        JSONObject meta=new JSONObject(new String(packet,4,n,StandardCharsets.UTF_8));
                        if(!"sbx".equals(meta.optString("source")))throw new IOException("Sumber frame bukan SBX.");
                        int w=meta.getInt("w"),h=meta.getInt("h");
                        if(w<=0||h<=0||(long)w*h>2000000)throw new IOException("Resolusi tidak valid.");
                        BitmapFactory.Options o=new BitmapFactory.Options();o.inMutable=true;o.inPreferredConfig=Bitmap.Config.ARGB_8888;
                        o.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(packet,4+n,packet.length-4-n,o);
                        if(o.outWidth!=w||o.outHeight!=h)throw new IOException("Dimensi frame berbeda.");
                        o.inJustDecodeBounds=false;Bitmap bitmap=BitmapFactory.decodeByteArray(packet,4+n,packet.length-4-n,o);
                        if(bitmap==null)throw new IOException("Frame tidak dapat dibaca.");draw(bitmap,meta);bitmap.prepareToDraw();long seq=meta.getLong("seq");
                        ui.post(()->{
                            if(stopped||socket!=ws)return;
                            if(SystemClock.elapsedRealtime()-arrived<2000){
                                image.setImageBitmap(bitmap);waitingShown=false;lastBitmap=bitmap;lastWall=System.currentTimeMillis();if(stored!=null&&SystemClock.elapsedRealtime()-lastSnapshot>3000){stored.remember(id,bitmap,lastWall);lastSnapshot=SystemClock.elapsedRealtime();}onFrame.run();lastFrame=SystemClock.elapsedRealtime();retries=0;if(windowStart==0)windowStart=lastFrame;frames++;
                                long elapsed=lastFrame-windowStart;double fps=elapsed<500?0:(frames-1)*1000.0/Math.max(1,elapsed);
                                status.setText(String.format(java.util.Locale.ROOT,"LIVE · %.1f fps · frame %d",fps,seq));
                                if(elapsed>3000){frames=1;windowStart=lastFrame;}
                            }
                            ws.send(ApiClient.json("type","frame_ack","seq",seq).toString());
                        });
                    }catch(Exception ex){ws.close(1002,"Invalid frame");}
                }
                @Override public void onFailure(WebSocket ws,Throwable e,Response r){if(r!=null&&r.code()==403){ui.post(()->{if(!stopped)status.setText("Kamera tidak aktif atau akses ditolak.");});return;}retry(ws);}
                @Override public void onClosed(WebSocket ws,int code,String reason){retry(ws);}
                @Override public void onClosing(WebSocket ws,int code,String reason){ws.close(code,reason);}
            },refreshSession);
            if(stopped)ws.cancel();else socket=ws;
        }catch(IOException|RuntimeException ex){retry(null);}});
    }
    private void retry(WebSocket failed){ui.post(()->{
        if(stopped||(failed!=null&&socket!=failed))return;socket=null;lastFrame=0;if(stored!=null&&lastBitmap!=null)stored.remember(id,lastBitmap,lastWall);onWaiting.run();waitingShown=true;
        status.setText("Live terputus. Menghubungkan ulang…");ui.removeCallbacks(reconnect);
        ui.postDelayed(reconnect,Math.min(10000,1000L<<Math.min(retries++,3)));
    });}
    private static void draw(Bitmap bitmap,JSONObject meta)throws JSONException{
        Canvas c=new Canvas(bitmap);Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);float width=Math.max(2,bitmap.getWidth()/320f),font=Math.max(12,bitmap.getWidth()/45f);
        p.setTextSize(font);p.setTypeface(Typeface.create(Typeface.SANS_SERIF,Typeface.BOLD));
        JSONArray objects=meta.optJSONArray("objects");
        if(objects!=null)for(int i=0;i<objects.length();i++){
            JSONArray o=objects.getJSONArray(i);String kind=o.getString(0);if(!kind.equals("helmet")&&!kind.equals("vest"))continue;
            p.setColor(kind.equals("helmet")?Color.rgb(255,201,40):Color.rgb(40,230,80));p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(width);
            c.drawRect((float)o.getDouble(2),(float)o.getDouble(3),(float)o.getDouble(4),(float)o.getDouble(5),p);
        }
        JSONArray people=meta.optJSONArray("people");
        if(people!=null)for(int i=0;i<people.length();i++){
            JSONObject person=people.getJSONObject(i);JSONArray b=person.getJSONArray("box");String state=person.optString("status");
            String label=state.equals("ok")?"APD lengkap":state.equals("no_helmet")?"Tanpa helm":state.equals("no_vest")?"Tanpa rompi":"Tanpa helm & rompi";
            int color=state.equals("ok")?Color.rgb(40,200,90):Color.rgb(240,70,70);float x=(float)b.getDouble(0),y=(float)b.getDouble(1);
            p.setColor(color);p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(width);c.drawRect(x,y,(float)b.getDouble(2),(float)b.getDouble(3),p);
            label+=" | orang "+Math.round(person.optDouble("conf")*100)+"%";float top=Math.max(font+4,y);p.setStyle(Paint.Style.FILL);
            c.drawRect(x,top-font-4,Math.min(bitmap.getWidth(),x+p.measureText(label)+6),top+2,p);p.setColor(Color.WHITE);c.drawText(label,x+3,top-2,p);
        }
    }
    void stop(){if(stored!=null&&lastBitmap!=null)stored.remember(id,lastBitmap,lastWall);stopped=true;ui.removeCallbacks(reconnect);ui.removeCallbacks(watchdog);WebSocket ws=socket;socket=null;
        if(ws!=null){ws.close(1000,"Screen closed");ws.cancel();}connector.shutdownNow();image.setImageDrawable(null);}
}
