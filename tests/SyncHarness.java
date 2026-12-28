package com.lanloom.flow;
import java.io.File;
public class SyncHarness {
    public static void main(String[] args) throws Exception {
        UiSync store = new UiSync(new File(args[0]),33);
        String result = "cached";
        try {
            if (args[1].equals("reject")) store.reject(2);
            else if (!args[1].equals("offline")) result = store.sync(args[1]) == null ? "unchanged" : "updated";
        } catch (UiBundle.NeedNewApp e) { result="native"; }
        catch (Exception e) { result="failed"; System.err.println(e.getClass().getName()); }
        UiBundle saved = store.cached();
        System.out.println(result+":"+saved.revision+":"+saved.idleSeconds);
    }
}
