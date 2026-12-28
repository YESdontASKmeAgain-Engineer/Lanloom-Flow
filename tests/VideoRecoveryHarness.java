package com.lanloom.flow;
import static com.lanloom.flow.VideoRecovery.Action.*;
public class VideoRecoveryHarness {
    static int count;
    static void check(boolean ok) { if (!ok) throw new AssertionError(count); count++; }
    public static void main(String[] args) {
        VideoRecovery v=new VideoRecovery();
        check(v.selected(true,true,false,true)==WAIT_FOR_CONFIG);
        check(v.scheduleRetry(true,false));
        check(!v.scheduleRetry(true,false));
        check(v.selected(true,true,false,false)==REQUEST_AVC);
        check(v.scheduleRetry(true,false));
        check(!v.scheduleRetry(true,false));
        check(v.selected(true,true,true,false)==KEEP_JPEG);
        check(!v.scheduleRetry(true,true));
        check(v.selected(true,false,false,false)==KEEP_JPEG);
        check(v.selected(false,true,false,true)==UNCHANGED);
        check(v.selected(false,true,false,false)==REQUEST_AVC);
        v.reset(); check(!v.scheduleRetry(true,false));
        for(int i=0;i<64;i++) {
            boolean actual=VideoRecovery.canRetry((i&1)!=0,(i&2)!=0,(i&4)!=0,(i&8)!=0,(i&16)!=0,(i&32)!=0);
            check(actual==(i==11));
        }
        System.out.println(count+" automatic recovery, manual JPEG, pending switch, background and disconnect checks OK");
    }
}
