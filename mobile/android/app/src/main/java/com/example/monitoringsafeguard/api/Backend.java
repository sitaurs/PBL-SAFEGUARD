package com.example.monitoringsafeguard.api;
import android.content.Context;
import com.example.monitoringsafeguard.BuildConfig;
import com.example.monitoringsafeguard.R;
import java.io.IOException;
public final class Backend {
    private static ApiClient client;
    private static String activeOrigin;
    private Backend() {}
    public static String origin(Context c) {
        String saved=c.getSharedPreferences("safeguard_environment",Context.MODE_PRIVATE).getString("origin","");
        return saved.isEmpty()?c.getString(R.string.default_backend_origin):saved;
    }
    public static synchronized ApiClient client(Context c) {
        String origin=origin(c);
        if(client==null||!origin.equals(activeOrigin)) {
            client=new ApiClient(origin,new SessionVault(c.getApplicationContext(),origin),BuildConfig.DEBUG);
            activeOrigin=origin;
        }
        return client;
    }
    public static synchronized void origin(Context c,String origin) throws IOException {
        ApiClient candidate=new ApiClient(origin,new SessionVault(c.getApplicationContext(),origin),BuildConfig.DEBUG);
        if(!candidate.origin().equals(Backend.origin(c)))candidate.clearLocalSession();
        if(!c.getSharedPreferences("safeguard_environment",Context.MODE_PRIVATE).edit().putString("origin",candidate.origin()).commit())
            throw new IOException("Alamat backend gagal disimpan.");
        client=null;activeOrigin=null;
    }
    public static boolean hasSession(Context c) {
        if(origin(c).isEmpty())return false;
        try { return !new SessionVault(c,origin(c)).session().optString("access_token","").isEmpty(); }
        catch(IOException ex) { return false; }
    }
}
