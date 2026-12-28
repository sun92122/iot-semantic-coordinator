import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Dependency-free Java 8 HTTP client for Eclipse OM2M Semantic IPE.
 * Uses ONLY JDK built-in HttpURLConnection (zero third-party OSGi JARs).
 */
public class CoordinatorClient {

    public static final String DEFAULT_ENDPOINT = "http://localhost:8000/api/v1/coordinate";

    private final String endpointUrl;
    private final int connectTimeoutMs;
    private final int readTimeoutMs;

    public CoordinatorClient() {
        this(DEFAULT_ENDPOINT, 1500, 3000);
    }

    public CoordinatorClient(String endpointUrl, int connectTimeoutMs, int readTimeoutMs) {
        this.endpointUrl = endpointUrl;
        this.connectTimeoutMs = connectTimeoutMs;
        this.readTimeoutMs = readTimeoutMs;
    }

    public static class DeviceState {
        public String state;
        public double powerW;
        public long lastSwitchTs;

        public DeviceState(String state, double powerW, long lastSwitchTs) {
            this.state = state;
            this.powerW = powerW;
            this.lastSwitchTs = lastSwitchTs;
        }
    }

    public static class TriggeredRule {
        public String ruleId;
        public String targetDevice;
        public String action;
        public double basePriority;
        public Double sensorValue;
        public Double threshold;
        public Double maxDeviation;
        public boolean isSafetyCritical;
        public Double baseWeight;
        public Double referenceUrgency;
        public Boolean isBooleanSensor;

        public TriggeredRule(
                String ruleId,
                String targetDevice,
                String action,
                double basePriority,
                Double sensorValue,
                Double threshold,
                Double maxDeviation,
                boolean isSafetyCritical) {
            this.ruleId = ruleId;
            this.targetDevice = targetDevice;
            this.action = action;
            this.basePriority = basePriority;
            this.sensorValue = sensorValue;
            this.threshold = threshold;
            this.maxDeviation = maxDeviation;
            this.isSafetyCritical = isSafetyCritical;
        }
    }

    public static class DispatchCommand {
        public final String targetDevice;
        public final String action;

        public DispatchCommand(String targetDevice, String action) {
            this.targetDevice = targetDevice;
            this.action = action;
        }

        @Override
        public String toString() {
            return targetDevice + ":" + action;
        }
    }

    public static class CoordinationRequest {
        public long timestamp;
        public double powerBudgetW;
        public Map<String, DeviceState> currentDeviceStates = new LinkedHashMap<String, DeviceState>();
        public List<TriggeredRule> triggeredRules = new ArrayList<TriggeredRule>();
    }

    public static class CoordinationResponse {
        public double decisionLatencyMs;
        public double totalAllocatedPowerW;
        public List<String> selectedRules = new ArrayList<String>();
        public List<String> rejectedByConflict = new ArrayList<String>();
        public List<String> queuedByResource = new ArrayList<String>();
        public List<DispatchCommand> dispatchCommands = new ArrayList<DispatchCommand>();
    }

    public CoordinationResponse coordinate(CoordinationRequest request) throws IOException {
        String bodyJson = serializeRequest(request);
        URL url = new URL(this.endpointUrl);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        try {
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(this.connectTimeoutMs);
            conn.setReadTimeout(this.readTimeoutMs);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=UTF-8");
            conn.setRequestProperty("Accept", "application/json");

            byte[] outBytes = bodyJson.getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(outBytes.length);
            OutputStream os = conn.getOutputStream();
            try {
                os.write(outBytes);
                os.flush();
            } finally {
                os.close();
            }

            int status = conn.getResponseCode();
            InputStream is = (status >= 200 && status < 300) ? conn.getInputStream() : conn.getErrorStream();
            String respBody = readAll(is);
            if (status < 200 || status >= 300) {
                throw new IOException("Coordinator sidecar returned HTTP " + status + ": " + respBody);
            }
            return parseResponse(respBody);
        } finally {
            conn.disconnect();
        }
    }

    public static String serializeRequest(CoordinationRequest req) {
        StringBuilder sb = new StringBuilder(512);
        sb.append("{");
        sb.append("\"timestamp\":").append(req.timestamp).append(",");
        sb.append("\"power_budget_w\":").append(fmtNum(req.powerBudgetW)).append(",");

        sb.append("\"current_device_states\":{");
        boolean firstDev = true;
        for (Map.Entry<String, DeviceState> entry : req.currentDeviceStates.entrySet()) {
            if (!firstDev) {
                sb.append(",");
            }
            firstDev = false;
            DeviceState ds = entry.getValue();
            sb.append(jsonString(entry.getKey())).append(":{");
            sb.append("\"state\":").append(jsonString(ds.state)).append(",");
            sb.append("\"power_w\":").append(fmtNum(ds.powerW)).append(",");
            sb.append("\"last_switch_ts\":").append(ds.lastSwitchTs);
            sb.append("}");
        }
        sb.append("},");

        sb.append("\"triggered_rules\":[");
        for (int i = 0; i < req.triggeredRules.size(); i++) {
            if (i > 0) {
                sb.append(",");
            }
            TriggeredRule r = req.triggeredRules.get(i);
            sb.append("{");
            sb.append("\"rule_id\":").append(jsonString(r.ruleId)).append(",");
            sb.append("\"target_device\":").append(jsonString(r.targetDevice)).append(",");
            sb.append("\"action\":").append(jsonString(r.action)).append(",");
            sb.append("\"base_priority\":").append(fmtNum(r.basePriority)).append(",");
            sb.append("\"sensor_value\":").append(r.sensorValue == null ? "null" : fmtNum(r.sensorValue)).append(",");
            sb.append("\"threshold\":").append(r.threshold == null ? "null" : fmtNum(r.threshold)).append(",");
            sb.append("\"max_deviation\":").append(r.maxDeviation == null ? "null" : fmtNum(r.maxDeviation)).append(",");
            sb.append("\"is_safety_critical\":").append(r.isSafetyCritical);
            if (r.baseWeight != null) {
                sb.append(",\"base_weight\":").append(fmtNum(r.baseWeight));
            }
            if (r.referenceUrgency != null) {
                sb.append(",\"reference_urgency\":").append(fmtNum(r.referenceUrgency));
            }
            if (r.isBooleanSensor != null) {
                sb.append(",\"is_boolean_sensor\":").append(r.isBooleanSensor.booleanValue());
            }
            sb.append("}");
        }
        sb.append("]}");
        return sb.toString();
    }

    @SuppressWarnings("unchecked")
    public static CoordinationResponse parseResponse(String json) {
        Object rootObj = new MiniJsonParser(json).parse();
        if (!(rootObj instanceof Map)) {
            throw new IllegalArgumentException("Expected JSON object response from coordinator");
        }
        Map<String, Object> root = (Map<String, Object>) rootObj;
        CoordinationResponse res = new CoordinationResponse();
        res.decisionLatencyMs = toDouble(root.get("decision_latency_ms"));
        res.totalAllocatedPowerW = toDouble(root.get("total_allocated_power_w"));
        res.selectedRules = toStringList(root.get("selected_rules"));
        res.rejectedByConflict = toStringList(root.get("rejected_by_conflict"));
        res.queuedByResource = toStringList(root.get("queued_by_resource"));

        Object cmdsObj = root.get("dispatch_commands");
        if (cmdsObj instanceof List) {
            for (Object item : (List<Object>) cmdsObj) {
                if (item instanceof Map) {
                    Map<String, Object> m = (Map<String, Object>) item;
                    String dev = String.valueOf(m.get("target_device"));
                    String act = String.valueOf(m.get("action"));
                    res.dispatchCommands.add(new DispatchCommand(dev, act));
                }
            }
        }
        return res;
    }

    private static String fmtNum(double v) {
        if (v == Math.rint(v) && Math.abs(v) < 1e12) {
            return String.format(Locale.US, "%.1f", v);
        }
        return Double.toString(v);
    }

    static String jsonString(String s) {
        if (s == null) {
            return "null";
        }
        StringBuilder sb = new StringBuilder(s.length() + 2);
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"':
                    sb.append("\\\"");
                    break;
                case '\\':
                    sb.append("\\\\");
                    break;
                case '\n':
                    sb.append("\\n");
                    break;
                case '\r':
                    sb.append("\\r");
                    break;
                case '\t':
                    sb.append("\\t");
                    break;
                default:
                    sb.append(c);
            }
        }
        sb.append('"');
        return sb.toString();
    }

    private static double toDouble(Object o) {
        if (o instanceof Number) {
            return ((Number) o).doubleValue();
        }
        return o == null ? 0.0 : Double.parseDouble(String.valueOf(o));
    }

    @SuppressWarnings("unchecked")
    private static List<String> toStringList(Object o) {
        if (!(o instanceof List)) {
            return Collections.emptyList();
        }
        List<String> out = new ArrayList<String>();
        for (Object item : (List<Object>) o) {
            out.add(String.valueOf(item));
        }
        return out;
    }

    private static String readAll(InputStream is) throws IOException {
        if (is == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8));
        try {
            String line;
            while ((line = br.readLine()) != null) {
                sb.append(line);
            }
        } finally {
            br.close();
        }
        return sb.toString();
    }

    /** Minimal pure-Java-8 recursive-descent JSON parser (objects, arrays, strings, numbers, bools, null). */
    static class MiniJsonParser {
        private final String src;
        private int pos = 0;

        MiniJsonParser(String src) {
            this.src = src;
        }

        Object parse() {
            skipWs();
            Object val = parseValue();
            skipWs();
            return val;
        }

        private Object parseValue() {
            skipWs();
            if (pos >= src.length()) {
                throw new IllegalArgumentException("Unexpected end of JSON");
            }
            char c = src.charAt(pos);
            if (c == '{') {
                return parseObject();
            } else if (c == '[') {
                return parseArray();
            } else if (c == '"') {
                return parseString();
            } else if (c == 't' && src.startsWith("true", pos)) {
                pos += 4;
                return Boolean.TRUE;
            } else if (c == 'f' && src.startsWith("false", pos)) {
                pos += 5;
                return Boolean.FALSE;
            } else if (c == 'n' && src.startsWith("null", pos)) {
                pos += 4;
                return null;
            } else {
                return parseNumber();
            }
        }

        private Map<String, Object> parseObject() {
            Map<String, Object> map = new LinkedHashMap<String, Object>();
            pos++; // '{'
            skipWs();
            if (pos < src.length() && src.charAt(pos) == '}') {
                pos++;
                return map;
            }
            while (pos < src.length()) {
                skipWs();
                String key = parseString();
                skipWs();
                expect(':');
                Object val = parseValue();
                map.put(key, val);
                skipWs();
                if (pos < src.length() && src.charAt(pos) == ',') {
                    pos++;
                } else {
                    expect('}');
                    break;
                }
            }
            return map;
        }

        private List<Object> parseArray() {
            List<Object> list = new ArrayList<Object>();
            pos++; // '['
            skipWs();
            if (pos < src.length() && src.charAt(pos) == ']') {
                pos++;
                return list;
            }
            while (pos < src.length()) {
                list.add(parseValue());
                skipWs();
                if (pos < src.length() && src.charAt(pos) == ',') {
                    pos++;
                } else {
                    expect(']');
                    break;
                }
            }
            return list;
        }

        private String parseString() {
            expect('"');
            StringBuilder sb = new StringBuilder();
            while (pos < src.length()) {
                char c = src.charAt(pos++);
                if (c == '"') {
                    return sb.toString();
                }
                if (c == '\\') {
                    char esc = src.charAt(pos++);
                    if (esc == '"' || esc == '\\' || esc == '/') {
                        sb.append(esc);
                    } else if (esc == 'n') {
                        sb.append('\n');
                    } else if (esc == 'r') {
                        sb.append('\r');
                    } else if (esc == 't') {
                        sb.append('\t');
                    } else if (esc == 'u') {
                        String hex = src.substring(pos, pos + 4);
                        sb.append((char) Integer.parseInt(hex, 16));
                        pos += 4;
                    } else {
                        sb.append(esc);
                    }
                } else {
                    sb.append(c);
                }
            }
            throw new IllegalArgumentException("Unterminated JSON string");
        }

        private Number parseNumber() {
            int start = pos;
            while (pos < src.length()) {
                char c = src.charAt(pos);
                if ((c >= '0' && c <= '9') || c == '-' || c == '+' || c == '.' || c == 'e' || c == 'E') {
                    pos++;
                } else {
                    break;
                }
            }
            String token = src.substring(start, pos);
            return Double.valueOf(token);
        }

        private void expect(char expected) {
            if (pos >= src.length() || src.charAt(pos) != expected) {
                throw new IllegalArgumentException("Expected '" + expected + "' at pos " + pos);
            }
            pos++;
        }

        private void skipWs() {
            while (pos < src.length()) {
                char c = src.charAt(pos);
                if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                    pos++;
                } else {
                    break;
                }
            }
        }
    }
}
