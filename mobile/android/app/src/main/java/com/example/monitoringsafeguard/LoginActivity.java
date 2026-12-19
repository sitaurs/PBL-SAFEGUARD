package com.example.monitoringsafeguard;

import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.EditText;
import android.widget.TextView;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import com.example.monitoringsafeguard.api.Backend;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Account login against the configured backend; no local account or simulated data. */
public class LoginActivity extends AppCompatActivity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private boolean visible, navigating;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        // Remove only obsolete prototype fixtures, never the encrypted backend session.
        for (String name : new String[]{"APD_User_Prefs","safeguard_demo_session_v2","safeguard_demo_data_v2"})
            getSharedPreferences(name,MODE_PRIVATE).edit().clear().apply();
        if (Backend.hasSession(this)) { openBackend(); return; }
        setContentView(R.layout.activity_login);
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.scroll_view_login),(v,insets)->{
            Insets bars=insets.getInsets(WindowInsetsCompat.Type.systemBars());
            v.setPadding(bars.left,bars.top,bars.right,bars.bottom);return insets;
        });
        TextView status=findViewById(R.id.login_service_status);
        EditText origin=findViewById(R.id.backend_origin);
        EditText username=findViewById(R.id.backend_username);
        EditText password=findViewById(R.id.backend_password);
        origin.setText(Backend.origin(this));
        findViewById(R.id.btn_server_settings).setOnClickListener(v->{
            View settings=findViewById(R.id.server_settings);
            settings.setVisibility(settings.getVisibility()==View.VISIBLE?View.GONE:View.VISIBLE);
        });
        View login=findViewById(R.id.btn_backend_login);
        login.setOnClickListener(v->{
            String address=origin.getText().toString().trim(),name=username.getText().toString().trim();
            String secret=password.getText().toString();
            if(address.isEmpty()){findViewById(R.id.server_settings).setVisibility(View.VISIBLE);origin.setError("Isi alamat server.");return;}
            if(name.isEmpty()){username.setError("Isi nama akun.");return;}
            if(secret.isEmpty()){password.setError("Isi kata sandi.");return;}
            login.setEnabled(false);status.setText("Menghubungkan ke layanan…");
            worker.execute(()->{
                try {
                    Backend.origin(this,address);Backend.client(this).login(name,secret);
                    runOnUiThread(()->{if(isDestroyed())return;password.setText("");if(visible)openBackend();});
                }catch(Exception ex){
                    runOnUiThread(()->{if(isDestroyed())return;login.setEnabled(true);status.setText(ex.getMessage());password.setText("");});
                }
            });
        });
    }
    @Override protected void onStart(){super.onStart();visible=true;if(!navigating&&Backend.hasSession(this))openBackend();}
    @Override protected void onStop(){visible=false;super.onStop();}
    @Override protected void onDestroy(){worker.shutdownNow();super.onDestroy();}
    private void openBackend(){
        if(navigating)return;navigating=true;
        startActivity(new Intent(this,ApiActivity.class));finish();
    }
}
