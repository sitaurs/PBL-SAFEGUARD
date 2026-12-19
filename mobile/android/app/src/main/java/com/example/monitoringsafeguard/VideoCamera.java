package com.example.monitoringsafeguard;

import android.content.Context;
import android.os.*;
import android.widget.TextView;
import androidx.media3.common.*;
import androidx.media3.datasource.okhttp.OkHttpDataSource;
import androidx.media3.exoplayer.*;
import androidx.media3.ui.PlayerView;
import com.example.monitoringsafeguard.api.ApiClient;
import java.util.*;
import java.util.concurrent.*;

/** Bounded native H.264 playback; reconnect refreshes authorization and origin. */
@androidx.annotation.OptIn(markerClass=androidx.media3.common.util.UnstableApi.class)
final class VideoCamera {
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final ExecutorService connector=Executors.newSingleThreadExecutor();
    private final Context context;
    private final ApiClient api;
    private final String camera;
    private final PlayerView view;
    private final TextView status;
    private ExoPlayer player;
    private final Runnable onUnavailable,onFrame,onWaiting;
    private final LastFrameStore frames;
    private long lastSnapshotAt,lastFrameWall;
    private boolean hasRendered;
    private final VideoHealth health=new VideoHealth();
    private boolean fallbackSent;
    private volatile boolean stopped;
    private int retries,lastCount;
    private long lastCountAt;
    private long liveAnchorAt,liveAnchorPosition;
    private final Runnable reconnect=()->connect(true);
    private final Runnable meter=new Runnable(){public void run(){
        if(stopped)return;
        if(health.expired(SystemClock.elapsedRealtime())){fallback();return;}
        if(player!=null&&player.getPlaybackState()==Player.STATE_READY){
            androidx.media3.exoplayer.DecoderCounters counters=player.getVideoDecoderCounters();
            if(counters!=null){counters.ensureUpdated();long at=SystemClock.elapsedRealtime();int count=counters.renderedOutputBufferCount;
                long behind=liveAnchorAt==0?0:(at-liveAnchorAt)-(player.getCurrentPosition()-liveAnchorPosition);
                // Progressive TS has no manifest live-edge. Preserve the first
                // frame's wall/media-clock relation so a rebuffer cannot leave
                // playback permanently behind. Speed up existing frames only.
                float speed=behind>500?1.25f:behind>150?1.10f:1f;
                if(Math.abs(player.getPlaybackParameters().speed-speed)>.01f)player.setPlaybackSpeed(speed);
                if(lastCountAt>0)status.setText(String.format(Locale.ROOT,"LIVE · Video · %.1f fps%s",(count-lastCount)*1000.0/Math.max(1,at-lastCountAt),speed>1?" · mengejar live":""));
                if(count>lastCount){retries=0;health.rendered(at);hasRendered=true;lastFrameWall=System.currentTimeMillis();rememberFrame(false);}lastCount=count;lastCountAt=at;
            }
        }
        ui.postDelayed(this,1000);
    }};
    VideoCamera(Context c,ApiClient api,String id,PlayerView view,TextView status,Runnable onUnavailable,LastFrameStore frames,Runnable onFrame,Runnable onWaiting){
        context=c;this.api=api;camera=id;this.view=view;this.status=status;this.onUnavailable=onUnavailable;this.frames=frames;this.onFrame=onFrame;this.onWaiting=onWaiting;
        view.setUseController(false);view.setKeepContentOnPlayerReset(true);ui.post(meter);connect(false);
    }
    private void connect(boolean refresh){
        if(stopped||fallbackSent)return;health.attempting(SystemClock.elapsedRealtime());status.setText(refresh?"Menyambungkan ulang video…":"Menghubungkan video…");
        connector.execute(()->{try{
            if(refresh)api.refreshMediaSession();
            if(!api.media(camera).optBoolean("video_available")){ui.post(this::fallback);return;}
            String url=api.mediaUrl(camera,"/video.ts"),authorization=api.mediaAuthorization();
            ui.post(()->{
                if(stopped||fallbackSent)return;releasePlayer();
                OkHttpDataSource.Factory http=new OkHttpDataSource.Factory(api.videoClient()).setDefaultRequestProperties(Collections.singletonMap("Authorization",authorization));
                DefaultLoadControl buffer=new DefaultLoadControl.Builder().setBufferDurationsMs(150,400,50,100).setPrioritizeTimeOverSizeThresholds(true).build();
                player=new ExoPlayer.Builder(context).setLoadControl(buffer).build();view.setPlayer(player);final ExoPlayer current=player;
                player.addListener(new Player.Listener(){
                    public void onRenderedFirstFrame(){if(!stopped&&!fallbackSent&&player==current){health.rendered(SystemClock.elapsedRealtime());hasRendered=true;lastFrameWall=System.currentTimeMillis();onFrame.run();ui.postDelayed(()->{if(player==current)rememberFrame(false);},100);if(liveAnchorAt==0){liveAnchorAt=SystemClock.elapsedRealtime();liveAnchorPosition=player.getCurrentPosition();}}}
                    public void onPlaybackStateChanged(int state){if(stopped||fallbackSent||player!=current)return;status.setText(state==Player.STATE_READY?"LIVE · Video":state==Player.STATE_BUFFERING?"Menunggu frame video…":"Video terhenti");if(state==Player.STATE_ENDED)retry();}
                    public void onPlayerError(PlaybackException error){if(!stopped&&!fallbackSent&&player==current)retry();}
                });
                MediaItem item=new MediaItem.Builder().setUri(url).setMimeType(MimeTypes.VIDEO_MP2T).build();
                androidx.media3.extractor.DefaultExtractorsFactory extractors=new androidx.media3.extractor.DefaultExtractorsFactory()
                        .setTsExtractorMode(androidx.media3.extractor.ts.TsExtractor.MODE_SINGLE_PMT)
                        .setTsExtractorTimestampSearchBytes(188*20);
                // Check load control after small media reads, rather than a large
                // progressive-download batch that can overshoot the live buffer.
                player.setMediaSource(new androidx.media3.exoplayer.source.ProgressiveMediaSource.Factory(http,extractors)
                        .setContinueLoadingCheckIntervalBytes(188*32).createMediaSource(item));health.awaitingFrame(SystemClock.elapsedRealtime());player.prepare();player.play();
            });
        }catch(Exception e){ui.post(()->{if(!stopped){status.setText(e.getMessage());retry();}});}});
    }
    private void fallback(){
        if(stopped||fallbackSent)return;fallbackSent=true;ui.removeCallbacksAndMessages(null);releasePlayer();
        status.setText("Video belum lancar · beralih ke jalur cadangan…");onUnavailable.run();
    }
    private void retry(){
        if(stopped||fallbackSent)return;
        if(health.failed()){fallback();return;}
        health.attempting(SystemClock.elapsedRealtime());ui.removeCallbacks(reconnect);releasePlayer();onWaiting.run();
        status.setText("Video terputus · menyambungkan ulang…");ui.postDelayed(reconnect,Math.min(10000,1000L<<Math.min(retries++,3)));
    }
    private void rememberFrame(boolean force){
        if(frames==null||!hasRendered||player==null||(!force&&SystemClock.elapsedRealtime()-lastSnapshotAt<3000))return;
        android.view.View surface=view.getVideoSurfaceView();
        if(surface instanceof android.view.TextureView&&((android.view.TextureView)surface).isAvailable()){
            VideoSize size=player.getVideoSize();int w=size.width>0?size.width:640,h=size.height>0?size.height:480;
            if(w>1024){h=Math.max(1,h*1024/w);w=1024;}
            try{android.graphics.Bitmap image=((android.view.TextureView)surface).getBitmap(w,h);if(image!=null){frames.remember(camera,image,lastFrameWall);lastSnapshotAt=SystemClock.elapsedRealtime();}}catch(RuntimeException ignored){}
        }
    }
    private void releasePlayer(){rememberFrame(true);view.setPlayer(null);if(player!=null){player.release();player=null;}lastCount=0;lastCountAt=0;liveAnchorAt=0;liveAnchorPosition=0;hasRendered=false;lastFrameWall=0;}
    void stop(){stopped=true;connector.shutdownNow();ui.removeCallbacksAndMessages(null);releasePlayer();}
}
