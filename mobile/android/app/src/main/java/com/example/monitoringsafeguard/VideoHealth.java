package com.example.monitoringsafeguard;

/** Monotonic liveness and consecutive failures, independent of player callbacks. */
final class VideoHealth {
    private long attemptAt=-1,frameWaitAt=-1,lastFrameAt=-1;
    private int failures;
    void attempting(long now){if(attemptAt<0)attemptAt=now;lastFrameAt=-1;}
    void awaitingFrame(long now){if(frameWaitAt<0)frameWaitAt=now;}
    void rendered(long now){lastFrameAt=now;attemptAt=-1;frameWaitAt=-1;failures=0;}
    boolean failed(){return ++failures>=2;}
    boolean expired(long now){
        if(lastFrameAt>=0)return now-lastFrameAt>5000;
        // Route/auth preparation has its own ceiling. Once decoding starts,
        // retries share a short first-frame budget rather than resetting it.
        return (attemptAt>=0&&now-attemptAt>8000)||(frameWaitAt>=0&&now-frameWaitAt>3000);
    }
}
