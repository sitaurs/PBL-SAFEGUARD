package com.example.monitoringsafeguard;

import android.app.Activity;
import android.text.InputType;
import android.view.View;
import android.widget.*;
import androidx.appcompat.app.AlertDialog;
import com.example.monitoringsafeguard.api.*;
import com.example.monitoringsafeguard.ui.Ui;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.ExecutorService;

/** Admin forms based on the provided flat request schemas. Server remains the permission authority. */
public final class AdminUi {
    private AdminUi() {}
    private interface Loaded {void accept(JSONObject value) throws Exception;}
    private static void work(Activity a,ExecutorService worker,java.util.concurrent.Callable<JSONObject> task,Loaded loaded) {
        worker.execute(()->{
            try{JSONObject value=task.call();a.runOnUiThread(()->{
                if(a.isDestroyed()||a.isFinishing())return;try{loaded.accept(value);}catch(Exception ex){error(a,ex);}
            });}catch(Exception ex){a.runOnUiThread(()->{if(!a.isDestroyed()&&!a.isFinishing())error(a,ex);});}
        });
    }
    private static void error(Activity a,Exception ex) {
        new AlertDialog.Builder(a).setTitle("Aksi belum selesai").setMessage(ex.getMessage()).setPositiveButton("Tutup",null).show();
    }
    public static void open(Activity a,ApiClient api,ExecutorService worker,Runnable changed) {
        String[] names={"Pengguna","Area","Penugasan area","Registry kamera","Gateway"};
        new AlertDialog.Builder(a).setTitle("Administrasi").setItems(names,(d,n)->{
            String[] collection={"/api/v1/admin/users","/api/v1/areas","/api/v1/admin/assignments","/api/v1/admin/cameras","/api/v1/admin/gateways"};
            String[] create={"/api/v1/admin/users","/api/v1/admin/areas","/api/v1/admin/assignments","/api/v1/admin/cameras","/api/v1/admin/gateways"};
            String[] schema={"User","Area","Assignment","Camera","Gateway"};
            listing(a,api,worker,names[n],collection[n],create[n],schema[n],changed);
        }).setNegativeButton("Tutup",null).show();
    }
    private static void listing(Activity a,ApiClient api,ExecutorService worker,String title,String path,String create,String schema,Runnable changed) {
        LinearLayout content=Ui.column(a);content.setPadding(24,8,24,8);ScrollView scroll=new ScrollView(a);scroll.addView(content);
        AlertDialog dialog=new AlertDialog.Builder(a).setTitle(title).setView(scroll).setNegativeButton("Tutup",null).create();
        Ui.button(a,content,"Tambah",v->form(a,api,worker,create,"POST",schema+"Create",null,()->{
            dialog.dismiss();listing(a,api,worker,title,path,create,schema,changed);changed.run();
        }));
        loadList(a,api,worker,content,path,null,create,schema,()->{
            dialog.dismiss();listing(a,api,worker,title,path,create,schema,changed);changed.run();
        });
        dialog.show();
    }
    private static String label(JSONObject o) {
        return o.optString("display_name",o.optString("name",o.optString("label",o.optString("user_id",o.optString("id")))));
    }
    private static void loadList(Activity a,ApiClient api,ExecutorService worker,LinearLayout content,String path,String cursor,
                                 String create,String schema,Runnable changed) {
        Map<String,String> q=new LinkedHashMap<>();q.put("limit","20");if(cursor!=null)q.put("cursor",cursor);
        work(a,worker,()->api.get(path,q),page->{
            JSONArray data=page.getJSONArray("data");
            for(int n=0;n<data.length();n++) {
                JSONObject row=data.getJSONObject(n);LinearLayout card=Ui.card(a,content);
                Ui.text(a,card,label(row),16,Ui.INK,true);
                if(row.has("role"))Ui.hint(a,card,"Hak akses: "+row.optString("role"));
                if(row.has("active"))Ui.hint(a,card,row.optBoolean("active")?"Aktif":"Nonaktif");
                if("Assignment".equals(schema)) {
                    Ui.hint(a,card,"Pengguna: "+row.optString("user_id")+"\nArea: "+row.optString("area_id"));
                    Ui.button(a,card,"Hapus penugasan",v->new AlertDialog.Builder(a).setTitle("Hapus penugasan ini?")
                            .setMessage("Akses area pengguna akan diperiksa ulang oleh backend.").setNegativeButton("Batal",null)
                            .setPositiveButton("Hapus",(d,w)->work(a,worker,()->api.mutate("DELETE",create+"/"+row.getString("id"),null),x->changed.run())).show());
                } else Ui.button(a,card,"Ubah",v->form(a,api,worker,create+"/"+row.optString("id"),"PATCH",schema+"Patch",row,changed));
            }
            JSONObject meta=page.getJSONObject("page");
            if(meta.optBoolean("has_more"))Ui.button(a,content,"Muat lebih banyak",v->{
                v.setEnabled(false);loadList(a,api,worker,content,path,meta.optString("next_cursor"),create,schema,changed);
            });
        });
    }
    private static JSONObject schema(Activity a,String name) throws Exception {
        try(InputStream in=a.getAssets().open("backend_forms.json");ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[4096];int n;while((n=in.read(buf))!=-1)out.write(buf,0,n);
            return new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8)).getJSONObject(name);
        }
    }
    private static String fieldLabel(String name) {
        Map<String,String> labels=new HashMap<>();
        labels.put("username","Nama akun");labels.put("display_name","Nama pengguna");labels.put("password","Kata sandi");
        labels.put("role","Hak akses");labels.put("active","Aktif");labels.put("enabled","Diaktifkan");
        labels.put("name","Nama");labels.put("area_id","Area");labels.put("gateway_id","Gateway");labels.put("user_id","Pengguna");
        labels.put("source_camera_id","ID kamera STB");labels.put("kind","Jenis penerima");labels.put("label","Nama penerima");
        labels.put("target","Nomor E.164 atau ID grup");labels.put("reminders_enabled","Pengingat aktif");
        labels.put("reminder_interval_seconds","Jeda pengingat (detik)");labels.put("max_reminders","Batas pengingat");
        labels.put("max_initial_age_seconds","Batas usia peringatan awal (detik)");labels.put("evidence_wait_seconds","Waktu tunggu foto (detik)");
        return labels.getOrDefault(name,name);
    }
    private static JSONArray choices(ApiClient api,String field) throws Exception {
        String path=field.equals("area_id")?"/api/v1/areas":field.equals("gateway_id")?"/api/v1/admin/gateways":"/api/v1/admin/users";
        JSONArray result=new JSONArray();String cursor=null;Set<String> seen=new HashSet<>();
        do {
            Map<String,String> query=new LinkedHashMap<>();query.put("limit","100");if(cursor!=null)query.put("cursor",cursor);
            JSONObject page=api.get(path,query);JSONArray rows=page.getJSONArray("data");
            for(int n=0;n<rows.length();n++)result.put(rows.getJSONObject(n));
            JSONObject meta=page.getJSONObject("page");cursor=meta.optBoolean("has_more")?meta.optString("next_cursor"):null;
            if(cursor!=null&&(!seen.add(cursor)||cursor.isEmpty()))throw new IOException("Cursor pilihan tidak valid.");
        } while(cursor!=null);
        return result;
    }
    public static JSONArray picChoices(ApiClient api,String area) throws Exception {
        JSONArray all=choices(api,"user_id"),result=new JSONArray();
        for(int n=0;n<all.length();n++) {
            JSONObject user=all.getJSONObject(n);
            if(!"pic".equals(user.optString("role"))||!user.optBoolean("active"))continue;
            JSONArray assigned=user.optJSONArray("area_ids");
            if(assigned!=null)for(int j=0;j<assigned.length();j++)if(area.equals(assigned.getString(j))) {result.put(user);break;}
        }
        return result;
    }
    private static void form(Activity a,ApiClient api,ExecutorService worker,String path,String method,String schemaName,
                             JSONObject initial,Runnable changed) {
        work(a,worker,()->{
            JSONObject definition=schema(a,schemaName),properties=definition.getJSONObject("properties"),lookups=new JSONObject();
            for(String key:Arrays.asList("area_id","gateway_id","user_id"))
                if(properties.has(key))lookups.put(key,choices(api,key));
            return ApiClient.json("definition",definition,"lookups",lookups);
        },bundle->{
            JSONObject definition=bundle.getJSONObject("definition"),props=definition.getJSONObject("properties");
            JSONObject lookups=bundle.getJSONObject("lookups");JSONArray required=definition.optJSONArray("required");
            Set<String> must=new HashSet<>();if(required!=null)for(int n=0;n<required.length();n++)must.add(required.getString(n));
            LinearLayout form=Ui.column(a);form.setPadding(24,8,24,8);Map<String,View> fields=new LinkedHashMap<>();
            Map<String,List<String>> values=new HashMap<>();
            for(Iterator<String> it=props.keys();it.hasNext();) {
                String key=it.next();JSONObject spec=props.getJSONObject(key);
                Ui.hint(a,form,fieldLabel(key)+(must.contains(key)?" *":""));
                JSONArray enums=spec.optJSONArray("enum"),lookup=lookups.optJSONArray(key);
                if(enums!=null||lookup!=null) {
                    List<String> options=new ArrayList<>(),ids=new ArrayList<>();
                    options.add("Pilih…");ids.add("");
                    if(enums!=null)for(int n=0;n<enums.length();n++){String value=enums.getString(n);options.add(value);ids.add(value);}
                    if(lookup!=null)for(int n=0;n<lookup.length();n++){JSONObject row=lookup.getJSONObject(n);options.add(label(row));ids.add(row.getString("id"));}
                    Spinner view=new Spinner(a);Ui.bindSpinner(a,view,options);view.setLayoutParams(new LinearLayout.LayoutParams(-1,Ui.dp(a,52)));
                    if(initial!=null)view.setSelection(Math.max(0,ids.indexOf(initial.optString(key))));
                    form.addView(view);fields.put(key,view);values.put(key,ids);
                } else if("boolean".equals(spec.optString("type"))) {
                    CheckBox view=new CheckBox(a);view.setText(fieldLabel(key));
                    view.setChecked(initial!=null?initial.optBoolean(key):spec.optBoolean("default",false));
                    form.addView(view);fields.put(key,view);
                } else {
                    EditText view=new EditText(a);view.setTypeface(android.graphics.Typeface.DEFAULT,android.graphics.Typeface.BOLD);view.setSingleLine(true);view.setHint(fieldLabel(key));
                    boolean password=key.equals("password");
                    view.setInputType(password?InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD:
                            "integer".equals(spec.optString("type"))?InputType.TYPE_CLASS_NUMBER:InputType.TYPE_CLASS_TEXT);
                    if(password)view.setSaveEnabled(false);
                    if(initial!=null&&!initial.isNull(key))view.setText(initial.optString(key));
                    form.addView(view);fields.put(key,view);
                }
            }
            ScrollView scroll=new ScrollView(a);scroll.addView(form);
            AlertDialog dialog=new AlertDialog.Builder(a).setTitle(initial==null?"Tambah data":"Ubah data").setView(scroll)
                    .setNegativeButton("Batal",null).setPositiveButton("Simpan",null).create();
            dialog.setOnShowListener(d->dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
                JSONObject body=new JSONObject();
                try {
                    for(Map.Entry<String,View> field:fields.entrySet()) {
                        String key=field.getKey();View view=field.getValue();JSONObject spec=props.getJSONObject(key);Object value;
                        if(view instanceof CheckBox)value=((CheckBox)view).isChecked();
                        else {
                            String text=view instanceof Spinner?values.get(key).get(((Spinner)view).getSelectedItemPosition()):
                                    ((EditText)view).getText().toString();
                            if(!key.equals("password"))text=text.trim();
                            if(text.isEmpty()) {
                                if(must.contains(key))throw new IllegalArgumentException(fieldLabel(key)+" wajib diisi.");
                                continue;
                            }
                            if("integer".equals(spec.optString("type"))) {
                                long number=Long.parseLong(text);
                                if(number<spec.optLong("minimum",Long.MIN_VALUE)||number>spec.optLong("maximum",Long.MAX_VALUE))
                                    throw new IllegalArgumentException(fieldLabel(key)+" di luar batas.");
                                value=number;
                            } else {
                                if(text.length()<spec.optInt("minLength",0)||text.length()>spec.optInt("maxLength",Integer.MAX_VALUE))
                                    throw new IllegalArgumentException("Periksa panjang "+fieldLabel(key)+".");
                                value=text;
                            }
                        }
                        if(initial==null||"PUT".equals(method)||!String.valueOf(value).equals(initial.optString(key)))body.put(key,value);
                    }
                    if(body.length()==0)throw new IllegalArgumentException("Belum ada perubahan.");
                }catch(Exception ex){error(a,ex);return;}
                dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(false);
                worker.execute(()->{
                    try {
                        JSONObject response=api.mutate(method,path,body);
                        a.runOnUiThread(()->{
                            if(a.isDestroyed())return;dialog.dismiss();
                            // A gateway credential is shown only to the authenticated admin, never logged/cached.
                            String token=response.optString("device_token","");
                            if(!token.isEmpty()) {
                                TextView secret=new TextView(a);secret.setText(token);secret.setTextIsSelectable(true);secret.setPadding(24,24,24,24);
                                new AlertDialog.Builder(a).setTitle("Token gateway baru").setMessage("Simpan di konfigurasi STB. Token ini bukan token login Android.")
                                        .setView(secret).setPositiveButton("Tutup",null).show();
                            }
                            changed.run();
                        });
                    }catch(Exception ex){a.runOnUiThread(()->{if(!a.isDestroyed()) {dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(true);error(a,ex);}});}
                });
            }));dialog.show();
        });
    }
    public static void notifications(Activity a,ApiClient api,ExecutorService worker,String area,String name) {
        String path="/api/v1/admin/areas/"+area;
        new AlertDialog.Builder(a).setTitle("WhatsApp • "+name).setItems(new String[]{"Penerima","Pengaturan pengingat"},(d,n)->{
            if(n==0)listing(a,api,worker,"Penerima • "+name,path+"/recipients",path+"/recipients","Recipient",()->{});
            else work(a,worker,()->api.get(path+"/notification-settings",null),
                    value->form(a,api,worker,path+"/notification-settings","PUT","NotificationSettings",value,()->{}));
        }).setNegativeButton("Tutup",null).show();
    }
}
