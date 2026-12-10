package com.example.monitoringsafeguard.api;
import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONObject;
/** AES-GCM encrypted session and uncertain-mutation keys; encryption key stays in AndroidKeyStore. */
public final class SessionVault implements ApiClient.Vault {
    private final SharedPreferences prefs;
    private final String origin;
    public SessionVault(Context context,String origin) {
        prefs=context.getSharedPreferences("safeguard_backend_v1",Context.MODE_PRIVATE);this.origin=origin;
    }
    private SecretKey key() throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");store.load(null);
        String alias="safeguard_backend_v1";
        if(store.containsAlias(alias))return (SecretKey)store.getKey(alias,null);
        KeyGenerator generator=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return generator.generateKey();
    }
    private synchronized JSONObject load(String name) throws IOException {
        String text=prefs.getString(name,null);if(text==null)return new JSONObject();
        try {
            byte[] all=Base64.decode(text,Base64.NO_WRAP);
            if(all.length<28)throw new IOException("Sesi rusak.");
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,all,0,12));
            cipher.updateAAD((origin+"\n"+name).getBytes(StandardCharsets.UTF_8));
            return ApiClient.object(new String(cipher.doFinal(all,12,all.length-12),StandardCharsets.UTF_8));
        } catch(Exception ex) { clear();throw new IOException("Sesi tidak dapat dibaca. Silakan masuk kembali."); }
    }
    private synchronized void save(String name,JSONObject value) throws IOException {
        try {
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());
            cipher.updateAAD((origin+"\n"+name).getBytes(StandardCharsets.UTF_8));
            byte[] nonce=cipher.getIV(),encrypted=cipher.doFinal(value.toString().getBytes(StandardCharsets.UTF_8));
            byte[] all=new byte[nonce.length+encrypted.length];System.arraycopy(nonce,0,all,0,nonce.length);System.arraycopy(encrypted,0,all,nonce.length,encrypted.length);
            if(!prefs.edit().putString(name,Base64.encodeToString(all,Base64.NO_WRAP)).commit())throw new IOException("Sesi gagal disimpan.");
        } catch(Exception ex) { throw new IOException("Sesi gagal disimpan."); }
    }
    @Override public JSONObject session() throws IOException { return load("session"); }
    @Override public void session(JSONObject value) throws IOException { save("session",value); }
    @Override public JSONObject pending() throws IOException { return load("pending"); }
    @Override public void pending(JSONObject value) throws IOException { save("pending",value); }
    @Override public synchronized void clear() throws IOException {
        if(!prefs.edit().clear().commit())throw new IOException("Sesi lokal gagal dibersihkan.");
    }
}
