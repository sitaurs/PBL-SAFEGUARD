package com.example.monitoringsafeguard;

import android.content.*;
import android.database.Cursor;
import android.database.sqlite.*;
import android.os.*;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.*;

/** Private, bounded SQLite read cache. Server responses remain authoritative.
 * No session tokens, mutations or live frames are stored in this database. */
final class SafeGuardRepository implements AutoCloseable {
    static final class Entry {
        final JSONObject value; final long at;
        Entry(JSONObject value,long at){this.value=value;this.at=at;}
    }
    private final SQLiteOpenHelper helper;
    private static final class Namespace {final Object lock=new Object();volatile int epoch;}
    private static final ConcurrentHashMap<String,Namespace> NAMESPACES=new ConcurrentHashMap<>();
    private final Namespace namespace;
    private final int epoch;
    private final Object databaseLock;
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private final Handler main=new Handler(Looper.getMainLooper());
    private final LinkedHashMap<String,Entry> memory=new LinkedHashMap<>(64,.75f,true);
    private volatile boolean closed,revoked;
    static String scope(String origin,String user){
        try {byte[] bytes=MessageDigest.getInstance("SHA-256").digest((origin+"\n"+user).getBytes(StandardCharsets.UTF_8));
            StringBuilder s=new StringBuilder();for(byte b:bytes)s.append(String.format(Locale.ROOT,"%02x",b));return s.toString();
        } catch(Exception ex){throw new IllegalStateException(ex);}
    }
    SafeGuardRepository(Context context,String origin,String user){
        String name="screens-"+scope(origin,user)+".db";namespace=NAMESPACES.computeIfAbsent(name,key->new Namespace());databaseLock=namespace.lock;epoch=namespace.epoch;
        helper=new SQLiteOpenHelper(context.getApplicationContext(),name,null,1){
            @Override public void onCreate(SQLiteDatabase db){db.execSQL("CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, body TEXT NOT NULL, at INTEGER NOT NULL)");}
            @Override public void onUpgrade(SQLiteDatabase db,int oldVersion,int newVersion){}
        };
    }
    private boolean revoked(){return revoked||namespace.epoch!=epoch;}
    synchronized Entry peek(String key){return revoked()?null:memory.get(key);}
    private synchronized void keep(String key,Entry entry){
        if(revoked())return;memory.put(key,entry);
        while(memory.size()>64)memory.remove(memory.keySet().iterator().next());
    }
    void read(String key,BooleanSupplier valid,Consumer<Entry> callback){
        if(closed||revoked())return;Entry hit=peek(key);
        if(hit!=null){if(valid.getAsBoolean())callback.accept(hit);return;}
        try{io.execute(()->{
            Entry result=null;
            synchronized(databaseLock){
                if(revoked())return;
                try(Cursor cursor=helper.getReadableDatabase().query("responses",new String[]{"body","at"},"key=?",new String[]{key},null,null,null)){
                    if(cursor.moveToFirst())result=new Entry(new JSONObject(cursor.getString(0)),cursor.getLong(1));
                }catch(Exception ignored){}
            }
            if(result!=null)keep(key,result);final Entry entry=result;
            main.post(()->{if(!closed&&!revoked()&&valid.getAsBoolean())callback.accept(entry);});
        });}catch(RejectedExecutionException ignored){}
    }
    void save(String key,JSONObject value){
        if(closed||revoked())return;
        final String json=value.toString();if(json.getBytes(StandardCharsets.UTF_8).length>524288)return;
        final long at=System.currentTimeMillis();
        try{keep(key,new Entry(new JSONObject(json),at));}catch(Exception ex){return;}
        try{io.execute(()->{
            if(revoked())return;
            synchronized(databaseLock){try{
                if(revoked())return;
                SQLiteDatabase db=helper.getWritableDatabase();ContentValues row=new ContentValues();
                row.put("key",key);row.put("body",json);row.put("at",at);
                db.insertWithOnConflict("responses",null,row,SQLiteDatabase.CONFLICT_REPLACE);
                db.execSQL("DELETE FROM responses WHERE key != 'bootstrap' AND key NOT IN (SELECT key FROM responses WHERE key != 'bootstrap' ORDER BY at DESC LIMIT 63)");
                // Keep the latest login bootstrap even when old pages are trimmed.
            }catch(SQLiteException ex){android.util.Log.w("SafeGuardCache","Cache write unavailable",ex);}}
        });}catch(RejectedExecutionException ignored){}
    }
    void invalidatePages(){
        synchronized(this){memory.clear();}
        try{io.execute(()->{synchronized(databaseLock){try{helper.getWritableDatabase().delete("responses","key != ?",new String[]{"bootstrap"});}catch(SQLiteException ignored){}}});}catch(RejectedExecutionException ignored){}
    }
    void clear(){
        synchronized(databaseLock){if(revoked()){close();return;}namespace.epoch++;revoked=true;}
        synchronized(this){memory.clear();}main.removeCallbacksAndMessages(null);
        try{io.execute(()->{synchronized(databaseLock){try{helper.getWritableDatabase().delete("responses",null,null);}catch(SQLiteException ignored){}}});}catch(RejectedExecutionException ignored){}
        close();
    }
    @Override public void close(){
        if(closed)return;closed=true;main.removeCallbacksAndMessages(null);
        try{io.execute(()->{synchronized(databaseLock){helper.close();}});}catch(RejectedExecutionException ignored){}io.shutdown();
    }
}
