package com.example.monitoringsafeguard;

import android.content.Context;
import android.graphics.Bitmap;
import android.os.Looper;
import org.json.JSONObject;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.Config;
import java.util.*;
import java.util.concurrent.atomic.*;
import java.util.function.BooleanSupplier;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

/** JVM tests, no emulator or physical-device rendering claims. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
public class PersistentCacheTest {
    private Context context;
    private final List<AutoCloseable> repositories=new ArrayList<>();
    private String user;
    @Before public void setup(){context=RuntimeEnvironment.getApplication();user=UUID.randomUUID().toString();}
    @After public void cleanup() throws Exception {for(AutoCloseable r:repositories)r.close();}
    private SafeGuardRepository repo(String origin,String account){
        SafeGuardRepository r=new SafeGuardRepository(context,origin,account);repositories.add(r);return r;
    }
    private void waitFor(BooleanSupplier done) throws Exception {
        long end=System.nanoTime()+10_000_000_000L;
        while(!done.getAsBoolean()&&System.nanoTime()<end){shadowOf(Looper.getMainLooper()).idle();Thread.sleep(10);}
        shadowOf(Looper.getMainLooper()).idle();assertTrue("asynchronous persistence did not finish",done.getAsBoolean());
    }
    private SafeGuardRepository.Entry read(SafeGuardRepository r,String key) throws Exception {
        AtomicBoolean done=new AtomicBoolean();AtomicReference<SafeGuardRepository.Entry> value=new AtomicReference<>();
        r.read(key,()->true,e->{value.set(e);done.set(true);});waitFor(done::get);return value.get();
    }
    private SafeGuardRepository.Entry awaitDisk(SafeGuardRepository r,String key) throws Exception {
        AtomicReference<SafeGuardRepository.Entry> entry=new AtomicReference<>();
        waitFor(()->{if(entry.get()!=null)return true;r.read(key,()->true,entry::set);return false;});return entry.get();
    }
    @Test public void pageSurvivesNewRepositoryAndDoesNotLeakAcrossAccountOrServer() throws Exception {
        String server="https://api.test";
        SafeGuardRepository first=repo(server,user);
        first.save("dashboard",new JSONObject().put("cameras_online",3));first.close();
        SafeGuardRepository reopened=repo(server,user);
        SafeGuardRepository.Entry entry=awaitDisk(reopened,"dashboard");
        assertEquals(3,entry.value.getInt("cameras_online"));assertTrue(entry.at>0);
        assertNull(read(repo(server,user+"other"),"dashboard"));
        assertNull(read(repo("https://other.test",user),"dashboard"));
    }
    @Test public void logoutPurgesDiskAndQueuedCallbacks() throws Exception {
        SafeGuardRepository first=repo("https://api.test",user);
        first.save("dashboard",new JSONObject().put("private",true));first.close();
        SafeGuardRepository active=repo("https://api.test",user);awaitDisk(active,"dashboard");active.clear();
        SafeGuardRepository fresh=repo("https://api.test",user);
        AtomicBoolean purged=new AtomicBoolean();
        waitFor(()->{fresh.read("missing",()->true,e->{
            // Read a new instance after the serialized delete transaction.
            try(android.database.sqlite.SQLiteDatabase db=context.openOrCreateDatabase("screens-"+SafeGuardRepository.scope("https://api.test",user)+".db",0,null);
                android.database.Cursor c=db.rawQuery("SELECT count(*) FROM responses",null)){if(c.moveToFirst()&&c.getInt(0)==0)purged.set(true);}
        });return purged.get();});
        assertNull(read(fresh,"dashboard"));
    }
    @Test public void staleReadNeverCallsAnInvalidScreen() throws Exception {
        SafeGuardRepository r=repo("https://api.test",user);AtomicInteger callbacks=new AtomicInteger();
        r.save("camera",new JSONObject().put("name","cam-3"));
        r.read("camera",()->false,e->callbacks.incrementAndGet());
        shadowOf(Looper.getMainLooper()).idle();assertEquals(0,callbacks.get());
    }
    @Test public void logoutInvalidatesAnotherOpenActivityRepository() throws Exception {
        SafeGuardRepository first=repo("https://api.test",user),other=repo("https://api.test",user);
        first.save("private",new JSONObject().put("count",3));awaitDisk(other,"private");
        first.clear();other.save("private",new JSONObject().put("count",9));
        assertNull(other.peek("private"));
    }
    @Test public void lastFrameSurvivesReopenWithOriginalTimestampAndScope() throws Exception {
        String origin="https://api.test";long timestamp=System.currentTimeMillis()-5000;
        LastFrameStore first=new LastFrameStore(context,origin,user);
        first.remember("cam-3",Bitmap.createBitmap(64,48,Bitmap.Config.ARGB_8888),timestamp);first.close();
        LastFrameStore second=new LastFrameStore(context,origin,user);
        AtomicReference<LastFrameStore.Entry> stored=new AtomicReference<>();
        waitFor(()->{second.load("cam-3",()->true,stored::set);return stored.get()!=null;});
        assertEquals(timestamp,stored.get().at);assertEquals(64,stored.get().bitmap.getWidth());
        LastFrameStore other=new LastFrameStore(context,origin,user+"other");AtomicBoolean done=new AtomicBoolean();
        other.load("cam-3",()->true,e->{assertNull(e);done.set(true);});waitFor(done::get);
        other.clear();second.clear();
    }
}
