package com.example.monitoringsafeguard;

/** Monotonic liveness and consecutive failures, independent of player callbacks. */
final class VideoHealth {
    private long attemptAt=-1,lastFrameAt=-1;
    private int failures;
    void attempting(long now){if(attemptAt<0)attemptAt=now;lastFrameAt=-1;}
    void rendered(long now){lastFrameAt=now;failures=0;}
    boolean failed(){return ++failures>=2;}
    boolean expired(long now){
        if(lastFrameAt>=0)return now-lastFrameAt>5000;
        return attemptAt>=0&&now-attemptAt>3000;
    }
}
