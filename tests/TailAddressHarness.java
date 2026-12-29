package com.lanloom.flow;
import java.io.IOException;
public class TailAddressHarness {
    public static void main(String[] args) throws Exception {
        for (String valid : new String[]{"100.64.0.1", "100.127.255.254", "100.93.2.71"}) {
            if (!LanClient.tailAddress(valid)) throw new AssertionError(valid);
            try { LanClient.requirePrivateRoute(valid); throw new AssertionError("no VPN"); }
            catch (IOException expected) { }
        }
        for (String invalid : new String[]{"100.63.0.1","100.128.0.1","100.64.256.1","100.64.0.","100.64.02.1","192.168.1.2","100.64.0.1.host"})
            if (LanClient.tailAddress(invalid)) throw new AssertionError(invalid);
        LanClient.vpnCheck = (ip, source) -> ip.equals("100.64.1.2");
        LanClient.requirePrivateRoute("100.64.1.2");
        LanClient.requirePrivateRoute("192.168.1.2");
        String[] parsed=LanClient.parseAddress("100.64.1.2:8765");
        if (!"100.64.1.2".equals(parsed[0]) || !"8765".equals(parsed[1])) throw new AssertionError();
        System.out.println("Android address boundaries and VPN gate passed");
    }
}
