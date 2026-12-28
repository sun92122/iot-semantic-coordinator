import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Deduplicates coordinated commands and suppresses no-op actuator writes before
 * dispatching oneM2M Control CIN requests to Eclipse OM2M IN-CSE.
 * Pure JDK 8 implementation with zero third-party JARs.
 */
public class ActionDispatcher {

    public interface CinSender {
        int sendCin(String targetDevice, String action, long timestamp) throws IOException;
    }

    private final CinSender sender;

    public ActionDispatcher() {
        this(new HttpOm2mCinSender("http://localhost:8080", "admin:admin"));
    }

    public ActionDispatcher(CinSender sender) {
        this.sender = sender;
    }

    /**
     * Deduplicate identical targetDevice commands and suppress commands whose action
     * equals the device's current state. Updates currentDeviceStates in place.
     */
    public List<CoordinatorClient.DispatchCommand> dispatch(
            List<CoordinatorClient.DispatchCommand> commands,
            Map<String, CoordinatorClient.DeviceState> currentDeviceStates,
            long timestamp) throws IOException {

        // Preserve deterministic order while deduplicating by targetDevice (last wins)
        Map<String, String> dedup = new LinkedHashMap<String, String>();
        if (commands != null) {
            for (CoordinatorClient.DispatchCommand cmd : commands) {
                if (cmd == null || cmd.targetDevice == null || cmd.action == null) {
                    continue;
                }
                dedup.put(cmd.targetDevice.trim(), cmd.action.trim().toUpperCase());
            }
        }

        List<CoordinatorClient.DispatchCommand> dispatched = new ArrayList<CoordinatorClient.DispatchCommand>();
        for (Map.Entry<String, String> entry : dedup.entrySet()) {
            String device = entry.getKey();
            String targetAction = entry.getValue();
            CoordinatorClient.DeviceState prev = currentDeviceStates.get(device);
            String currentAction = (prev == null || prev.state == null) ? "OFF" : prev.state.trim().toUpperCase();

            // Suppress no-op commands when target state equals current state
            if (currentAction.equals(targetAction)) {
                continue;
            }

            sender.sendCin(device, targetAction, timestamp);
            if (prev == null) {
                currentDeviceStates.put(device, new CoordinatorClient.DeviceState(targetAction, 0.0, timestamp));
            } else {
                prev.state = targetAction;
                prev.lastSwitchTs = timestamp;
            }
            dispatched.add(new CoordinatorClient.DispatchCommand(device, targetAction));
        }
        return dispatched;
    }

    /** Default JDK HttpURLConnection sender targeting Eclipse OM2M IN-CSE m2m:cin endpoint. */
    public static class HttpOm2mCinSender implements CinSender {
        private final String inCseBaseUrl;
        private final String origin;

        public HttpOm2mCinSender(String inCseBaseUrl, String origin) {
            this.inCseBaseUrl = inCseBaseUrl;
            this.origin = origin;
        }

        @Override
        public int sendCin(String targetDevice, String action, long timestamp) throws IOException {
            String endpoint = inCseBaseUrl + "/~/in-cse/in-name/Actuators/" + targetDevice + "/DATA";
            String content = "{\\\"device\\\":\\\"" + targetDevice + "\\\",\\\"action\\\":\\\"" + action
                    + "\\\",\\\"ts\\\":" + timestamp + "}";
            String payload = "{\"m2m:cin\":{\"cnf\":\"text/plain:0\",\"con\":\"" + content + "\"}}";

            URL url = new URL(endpoint);
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            try {
                conn.setRequestMethod("POST");
                conn.setConnectTimeout(1000);
                conn.setReadTimeout(1500);
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json;ty=4");
                conn.setRequestProperty("X-M2M-Origin", origin);

                byte[] bytes = payload.getBytes(StandardCharsets.UTF_8);
                conn.setFixedLengthStreamingMode(bytes.length);
                OutputStream os = conn.getOutputStream();
                try {
                    os.write(bytes);
                    os.flush();
                } finally {
                    os.close();
                }
                return conn.getResponseCode();
            } finally {
                conn.disconnect();
            }
        }
    }
}
