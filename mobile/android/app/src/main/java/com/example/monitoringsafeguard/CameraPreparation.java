package com.example.monitoringsafeguard;

import android.os.*;
import com.example.monitoringsafeguard.api.ApiClient;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.*;

/** Two bounded workers warm access only; no hidden players or streams. Main-thread owner. */
final class CameraPreparation implements AutoCloseable {
    private static final class Job {
        final ApiClient.ReadScope scope=new ApiClient.ReadScope();
        final List<Consumer<Boolean>> listeners=new ArrayList<>();
        Future<?> task;Boolean ready;long at;
    }
    private final ApiClient api;
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService io=Executors.newFixedThreadPool(2);
    private final Map<String,Job> jobs=new LinkedHashMap<>();
    private static final class Watch {
        final BooleanSupplier valid;final Consumer<Boolean> listener;
        Watch(BooleanSupplier valid,Consumer<Boolean> listener){this.valid=valid;this.listener=listener;}
    }
    private final Map<String,Watch> watches=new LinkedHashMap<>();
    private boolean closed;
    CameraPreparation(ApiClient api){this.api=api;}
    void prepare(String camera,BooleanSupplier valid,Consumer<Boolean> listener){
        if(closed)return;
        watches.put(camera,new Watch(valid,listener));
        Job job=jobs.get(camera);long now=SystemClock.elapsedRealtime();
        Consumer<Boolean> safe=ready->{if(!closed&&valid.getAsBoolean())listener.accept(ready);};
        if(job!=null&&job.ready!=null&&now-job.at<(job.ready?30000:15000)){safe.accept(job.ready);return;}
        if(job!=null&&job.ready==null){job.listeners.add(safe);return;}
        job=new Job();jobs.put(camera,job);job.listeners.add(safe);final Job current=job;
        current.task=io.submit(()->{
            boolean ready;
            try{api.readWith(current.scope,()->api.prepareMedia(camera));ready=true;}catch(Exception ex){ready=false;}
            final boolean result=ready;
            main.post(()->{
                if(closed||jobs.get(camera)!=current)return;
                current.ready=result;current.at=SystemClock.elapsedRealtime();
                List<Consumer<Boolean>> listeners=new ArrayList<>(current.listeners);current.listeners.clear();
                for(Consumer<Boolean> callback:listeners)callback.accept(result);
            });
        });
    }
    void maintain(){
        for(String camera:new ArrayList<>(watches.keySet())){
            Watch watch=watches.get(camera);
            if(!watch.valid.getAsBoolean()){
                watches.remove(camera);Job old=jobs.remove(camera);
                if(old!=null){old.scope.cancel();if(old.task!=null)old.task.cancel(true);}
                continue;
            }
            Job job=jobs.get(camera);
            if(job==null||job.ready!=null)prepare(camera,watch.valid,watch.listener);
        }
    }
    void stop(){
        for(Job job:jobs.values()){
            job.scope.cancel();if(job.task!=null)job.task.cancel(true);job.listeners.clear();
        }
        jobs.clear();watches.clear();main.removeCallbacksAndMessages(null);
    }
    @Override public void close(){closed=true;stop();io.shutdownNow();}
}
