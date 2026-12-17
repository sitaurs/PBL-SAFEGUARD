package com.example.monitoringsafeguard;

import android.os.Bundle;
import android.view.*;
import android.widget.*;
import androidx.annotation.*;
import androidx.fragment.app.Fragment;

/** Each navigation destination owns its view and saves its scroll position. */
public class MonitoringFragment extends Fragment {
    public MonitoringFragment(){super(R.layout.fragment_monitoring);}
    @Override public void onViewCreated(@NonNull View view,@Nullable Bundle state){
        super.onViewCreated(view,state);
        ((ApiActivity)requireActivity()).screenAttached((LinearLayout)view.findViewById(R.id.content_body));
    }
    @Override public void onPause(){
        View view=getView();
        if(view!=null)((ApiActivity)requireActivity()).rememberScroll(view.findViewById(R.id.content_body),((ScrollView)view).getScrollY());
        super.onPause();
    }
    @Override public void onDestroyView(){
        View view=getView();if(view!=null)((ApiActivity)requireActivity()).screenDetached(view.findViewById(R.id.content_body));super.onDestroyView();
    }
    public static final class Home extends MonitoringFragment {}
    public static final class Cameras extends MonitoringFragment {}
    public static final class Incidents extends MonitoringFragment {}
    public static final class Reports extends MonitoringFragment {}
    public static final class Profile extends MonitoringFragment {}
}
