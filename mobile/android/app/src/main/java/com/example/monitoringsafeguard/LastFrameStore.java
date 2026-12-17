package com.example.monitoringsafeguard;

import android.content.Context;
import android.graphics.*;
import android.os.*;
import android.util.AtomicFile;
import android.util.LruCache;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.*;

/** One private, dated poster per camera; it never represents a fresh observation. */
final class LastFrameStore {
    static final class Entry {
        final Bitmap bitmap;final long at;
        Entry(Bitmap bitmap,long at){this.bitmap=bitmap;this.at=at;}
    }
    private final File directory;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private final Object lock=new Object();
    private final Map<String,Entry> pending=new HashMap<>();
    private final Set<String> writing=new HashSet<>();
    private final LruCache<String,Entry> memory=new LruCache<String,Entry>(8*1024*1024){
        protected int sizeOf(String key,Entry e){return e.bitmap.getByteCount();}
    };
    private volatile boolean closed,discard;
    LastFrameStore(Context context,String origin,String user){
        directory=new File(context.getFilesDir(),"live-last-"+hash(origin+"/"+user));directory.mkdirs();
    }
    private static String hash(String value){
        try{byte[] b=MessageDigest.getInstance("SHA-256").digest(value.getBytes(java.nio.charset.StandardCharsets.UTF_8));StringBuilder s=new StringBuilder();for(byte x:b)s.append(String.format(Locale.ROOT,"%02x",x));return s.toString();}
        catch(Exception e){throw new IllegalStateException(e);}
    }
    void remember(String camera,Bitmap bitmap,long at){
        if(closed||bitmap==null||bitmap.isRecycled()||at<=0||(long)bitmap.getWidth()*bitmap.getHeight()>2000000)return;
        Entry e=new Entry(bitmap,at);memory.put(camera,e);
        synchronized(lock){pending.put(camera,e);if(!writing.add(camera))return;}
        try{io.execute(()->flush(camera));}catch(RejectedExecutionException ignored){}
    }
    private void flush(String camera){
        while(true){
            Entry e;synchronized(lock){e=pending.remove(camera);if(e==null||discard){writing.remove(camera);return;}}
            ByteArrayOutputStream data=new ByteArrayOutputStream();e.bitmap.compress(Bitmap.CompressFormat.JPEG,82,data);
            byte[] bytes=data.toByteArray();if(bytes.length>1048576)continue;
            synchronized(lock){
                if(discard)return;
                AtomicFile file=new AtomicFile(new File(directory,hash(camera)+".frame"));FileOutputStream out=null;
                try{out=file.startWrite();DataOutputStream d=new DataOutputStream(out);d.writeLong(e.at);d.writeInt(bytes.length);d.write(bytes);d.flush();file.finishWrite(out);out=null;trim();}
                catch(IOException ex){if(out!=null)file.failWrite(out);}
            }
        }
    }
    void load(String camera,BooleanSupplier valid,Consumer<Entry> loaded){
        if(closed)return;Entry hit=memory.get(camera);
        if(hit!=null){if(valid.getAsBoolean())loaded.accept(hit);return;}
        try{io.execute(()->{
            Entry e=read(camera);if(e!=null&&!closed)memory.put(camera,e);
            if(!closed)ui.post(()->{if(!closed&&valid.getAsBoolean())loaded.accept(e);});
        });}catch(RejectedExecutionException ignored){}
    }
    private Entry read(String camera){
        try{
            long at;byte[] bytes;
            synchronized(lock){
                if(discard)return null;
                try(DataInputStream in=new DataInputStream(new BufferedInputStream(new AtomicFile(new File(directory,hash(camera)+".frame")).openRead()))){
                    at=in.readLong();int n=in.readInt();if(at<=0||at>System.currentTimeMillis()+60000||n<4||n>1048576)return null;
                    bytes=new byte[n];in.readFully(bytes);
                }
            }
            BitmapFactory.Options options=new BitmapFactory.Options();options.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(bytes,0,bytes.length,options);
            if(options.outWidth<=0||options.outHeight<=0||(long)options.outWidth*options.outHeight>2000000)return null;
            Bitmap bitmap=BitmapFactory.decodeByteArray(bytes,0,bytes.length);return bitmap==null?null:new Entry(bitmap,at);
        }catch(IOException|RuntimeException e){return null;}
    }
    private void trim(){
        File[] files=directory.listFiles((dir,name)->name.endsWith(".frame"));if(files==null)return;
        Arrays.sort(files,Comparator.comparingLong(File::lastModified));long size=0;for(File f:files)size+=f.length();
        for(File f:files){if(size<=16L*1024*1024)break;long n=f.length();if(f.delete())size-=n;}
    }
    void clear(){closed=true;discard=true;io.shutdownNow();ui.removeCallbacksAndMessages(null);memory.evictAll();synchronized(lock){pending.clear();File[] files=directory.listFiles();if(files!=null)for(File f:files)f.delete();}}
    void close(){closed=true;ui.removeCallbacksAndMessages(null);io.shutdown();}
}
