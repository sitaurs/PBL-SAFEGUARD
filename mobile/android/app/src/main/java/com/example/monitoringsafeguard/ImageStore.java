package com.example.monitoringsafeguard;

import android.content.Context;
import android.graphics.*;
import android.os.*;
import android.util.LruCache;
import android.widget.*;
import com.example.monitoringsafeguard.api.ApiClient;
import org.json.JSONObject;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.BooleanSupplier;

/** Account/origin-scoped immutable evidence cache. No credentials are stored. */
final class ImageStore {
    private final ApiClient api;
    private final File dir;
    private final ExecutorService io=Executors.newFixedThreadPool(2);
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final LruCache<String,Bitmap> memory=new LruCache<String,Bitmap>(12*1024*1024){
        protected int sizeOf(String key,Bitmap image){return image.getByteCount();}
    };
    private final Map<String,List<Runnable>> waiting=new HashMap<>();
    private volatile boolean closed;
    private final Object diskLock=new Object();
    ImageStore(Context context,ApiClient api,String user) {
        this.api=api;dir=new File(context.getCacheDir(),"evidence-"+hash(api.origin()+"/"+user));dir.mkdirs();
    }
    private static String hash(String s){try{byte[] b=MessageDigest.getInstance("SHA-256").digest(s.getBytes(java.nio.charset.StandardCharsets.UTF_8));StringBuilder out=new StringBuilder();for(byte x:b)out.append(String.format(java.util.Locale.ROOT,"%02x",x));return out.toString();}catch(Exception e){throw new IllegalStateException(e);}}
    private String key(JSONObject ev){return hash(ev.optString("id")+"/"+ev.optString("sha256"));}
    void load(JSONObject ev,ImageView view,TextView status,BooleanSupplier valid){
        if(ev==null)return;
        // Do not queue an entire off-screen incident page ahead of the opened photo.
        if(!view.getGlobalVisibleRect(new android.graphics.Rect())){
            view.getViewTreeObserver().addOnPreDrawListener(new android.view.ViewTreeObserver.OnPreDrawListener(){
                public boolean onPreDraw(){
                    if(!valid.getAsBoolean()){view.getViewTreeObserver().removeOnPreDrawListener(this);return true;}
                    if(view.getGlobalVisibleRect(new android.graphics.Rect())){view.getViewTreeObserver().removeOnPreDrawListener(this);loadNow(ev,view,status,valid);}return true;
                }
            });return;
        }
        loadNow(ev,view,status,valid);
    }
    private void loadNow(JSONObject ev,ImageView view,TextView status,BooleanSupplier valid){
        if(ev==null)return;String key=key(ev);Bitmap hit=memory.get(key);
        if(hit!=null){if(valid.getAsBoolean()){view.setImageBitmap(hit);if(status!=null)status.setVisibility(android.view.View.GONE);}return;}
        request(ev,()->{if(!valid.getAsBoolean())return;Bitmap image=memory.get(key);if(image!=null){view.setImageBitmap(image);if(status!=null)status.setVisibility(android.view.View.GONE);}else if(status!=null){status.setText("Foto belum tersedia · ketuk untuk mencoba lagi");status.setOnClickListener(v->load(ev,view,status,valid));}});
    }
    void prefetch(JSONObject ev){if(ev!=null&&memory.get(key(ev))==null)request(ev,()->{});}
    private void request(JSONObject ev,Runnable ready){
        if(closed)return;String key=key(ev);
        synchronized(waiting){if(waiting.containsKey(key)){waiting.get(key).add(ready);return;}List<Runnable> listeners=new ArrayList<>();listeners.add(ready);waiting.put(key,listeners);}
        io.execute(()->{
            try{
                File file=new File(dir,key+".jpg");Bitmap bitmap=file.isFile()?BitmapFactory.decodeFile(file.getPath()):null;
                if(bitmap==null){ApiClient.Picture picture=api.picture(ev.optString("content_path"),null,false);BitmapFactory.Options options=new BitmapFactory.Options();options.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(picture.bytes,0,picture.bytes.length,options);if(options.outWidth<=0||options.outHeight<=0||(long)options.outWidth*options.outHeight>20000000)throw new IOException("Dimensi foto salah");options.inJustDecodeBounds=false;options.inSampleSize=1;while(Math.max(options.outWidth,options.outHeight)/options.inSampleSize>1280)options.inSampleSize=Math.max(2,options.inSampleSize*2);bitmap=BitmapFactory.decodeByteArray(picture.bytes,0,picture.bytes.length,options);if(bitmap==null)throw new IOException("Foto tidak valid");synchronized(diskLock){if(!closed){try(FileOutputStream f=new FileOutputStream(file)){f.write(picture.bytes);}trim();}}}
                if(!closed){bitmap.prepareToDraw();memory.put(key,bitmap);}
            }catch(Exception ignored){}
            List<Runnable> done;synchronized(waiting){done=waiting.remove(key);}if(done!=null&&!closed)ui.post(()->{for(Runnable callback:done)callback.run();});
        });
    }
    private void trim(){File[] files=dir.listFiles();if(files==null)return;Arrays.sort(files,Comparator.comparingLong(File::lastModified));long size=0;for(File f:files)size+=f.length();for(File f:files){if(size<40L*1024*1024)break;long length=f.length();if(f.delete())size-=length;}}
    void clear(){closed=true;io.shutdownNow();ui.removeCallbacksAndMessages(null);memory.evictAll();synchronized(diskLock){File[] files=dir.listFiles();if(files!=null)for(File file:files)file.delete();}}
    void close(){closed=true;io.shutdownNow();ui.removeCallbacksAndMessages(null);}
}
