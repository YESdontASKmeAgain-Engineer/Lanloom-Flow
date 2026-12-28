package com.lanloom.flow;
import org.json.JSONObject;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.nio.charset.StandardCharsets;
public class CheckUi {
    public static void main(String[] args) throws Exception {
        byte[] data = Files.readAllBytes(Paths.get(args[0]));
        UiBundle ui = UiBundle.parse(new JSONObject(new String(data,StandardCharsets.UTF_8)),Integer.MAX_VALUE);
        System.out.println("Verified signature, sections and bounds: UI " + ui.revision);
    }
}
