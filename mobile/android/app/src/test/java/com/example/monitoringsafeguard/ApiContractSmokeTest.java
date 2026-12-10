package com.example.monitoringsafeguard;
import com.example.monitoringsafeguard.api.*;
import org.json.*;
import org.junit.*;
import static org.junit.Assert.*;
import java.security.MessageDigest;
import java.util.*;

/** Optional wire test against the Python contract fixture plus the actual STB bridge. */
public class ApiContractSmokeTest {
    @Test public void stbIncidentEvidenceAndPreviewReachAndroidClient() throws Exception {
        String origin=System.getenv("SAFEGUARD_CONTRACT_MOCK_URL");
        Assume.assumeTrue("Run tools/contract_mock.py --fixture-bridge first",origin!=null&&!origin.isEmpty());
        ApiClientTest.MemoryVault vault=new ApiClientTest.MemoryVault();ApiClient api=new ApiClient(origin,vault,true);
        api.login("pic_lab","example-only-pass-123");
        JSONObject me=api.get("/api/v1/me",null);assertEquals("pic",me.getString("role"));
        JSONArray cameras=api.get("/api/v1/cameras",null).getJSONArray("data");
        String camera=null;
        for(int i=0;i<cameras.length();i++)if("cam-3".equals(cameras.getJSONObject(i).getString("source_camera_id")))camera=cameras.getJSONObject(i).getString("id");
        assertNotNull(camera);
        JSONArray records=api.get("/api/v1/incidents",null).getJSONArray("data");assertEquals(1,records.length());
        String id=records.getJSONObject(0).getString("id");
        JSONObject incident=api.get("/api/v1/incidents/"+id,null);
        assertEquals("active",incident.getString("detection_status"));assertEquals("new",incident.getString("handling_status"));
        JSONObject evidence=incident.getJSONObject("primary_evidence");assertEquals("available",incident.getString("evidence_status"));
        ApiClient.Picture photo=api.picture(evidence.getString("content_path"),null,false);
        StringBuilder digest=new StringBuilder();for(byte b:MessageDigest.getInstance("SHA-256").digest(photo.bytes))digest.append(String.format(Locale.ROOT,"%02x",b&255));
        assertEquals(evidence.getString("sha256"),digest.toString());
        ApiClient.Picture preview=api.picture("/api/v1/cameras/"+camera+"/preview",null,true);
        assertTrue(preview.bytes.length>1000);
        for(String status:Arrays.asList("accepted","in_progress","done")) {
            incident=api.mutate("PATCH","/api/v1/incidents/"+id+"/handling",
                    ApiClient.json("status",status,"expected_version",incident.getInt("version"),"note","Pengujian kontrak lokal."));
            assertEquals(status,incident.getString("handling_status"));assertEquals("active",incident.getString("detection_status"));
        }
        JSONObject note=api.mutate("POST","/api/v1/incidents/"+id+"/notes",ApiClient.json("text","Catatan uji lintas komponen."));
        assertEquals(id,note.getString("incident_id"));
        JSONObject report=api.mutate("POST","/api/v1/incidents/"+id+"/false-positive-reports",
                ApiClient.json("reason","Fixture simulasi, bukan pelanggaran lapangan."));
        assertEquals(id,report.getString("incident_id"));
        assertNotNull(api.get("/api/v1/incidents/"+id+"/timeline",null).getJSONArray("data"));
        assertNotNull(api.get("/api/v1/incidents/"+id+"/notifications",null).getJSONArray("data"));
        Map<String,String> range=new HashMap<>();range.put("from",WireTime.utc(System.currentTimeMillis()-86400000));
        range.put("to",WireTime.utc(System.currentTimeMillis()+1000));range.put("timezone","Asia/Jakarta");
        assertEquals(1,api.get("/api/v1/reports/incidents",range).getInt("total_incidents"));
        api.logout();assertEquals(0,vault.session().length());
    }
}
