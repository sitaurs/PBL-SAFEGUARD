package com.example.monitoringsafeguard;
import org.junit.Test;
import static org.junit.Assert.*;

public class VideoHealthTest {
    @Test public void noFramesCannotLeaveTheCameraWaitingForever(){
        VideoHealth h=new VideoHealth();assertFalse(h.expired(100000));h.attempting(1000);
        h.awaitingFrame(1000);
        assertFalse(h.expired(3999));assertTrue(h.expired(4001));
    }
    @Test public void aRecoveredStreamResetsFailuresButAStalledOneExpires(){
        VideoHealth h=new VideoHealth();h.attempting(100);assertFalse(h.failed());
        h.attempting(300);h.rendered(500);assertFalse(h.failed());
        h.rendered(800);assertFalse(h.expired(5799));assertTrue(h.expired(5801));
    }
    @Test public void reconnectDoesNotEraseConsecutiveDecoderFailures(){
        VideoHealth h=new VideoHealth();h.attempting(1000);assertFalse(h.failed());
        h.attempting(2000);assertFalse(h.expired(3000));assertTrue(h.failed());
    }
    @Test public void failedStartupCannotResetTheFallbackDeadline(){
        VideoHealth h=new VideoHealth();h.attempting(1000);h.awaitingFrame(1000);h.failed();h.attempting(3500);h.awaitingFrame(3500);
        assertTrue(h.expired(4001));
    }
    @Test public void successfulPlaybackGivesReconnectAFreshBudget(){
        VideoHealth h=new VideoHealth();h.attempting(1000);h.awaitingFrame(1100);h.rendered(2000);h.rendered(600000);
        assertFalse(h.failed());h.attempting(600100);
        assertFalse(h.expired(600101));h.awaitingFrame(600500);
        assertFalse(h.expired(603499));assertTrue(h.expired(603501));
    }
    @Test public void accessPreparationDoesNotSpendTheDecoderBudgetButIsBounded(){
        VideoHealth h=new VideoHealth();h.attempting(1000);
        assertFalse(h.expired(4500));h.awaitingFrame(4500);
        assertFalse(h.expired(7499));assertTrue(h.expired(7501));
        h=new VideoHealth();h.attempting(1000);h.attempting(7000);
        assertFalse(h.expired(8999));assertTrue(h.expired(9001));
    }
}
