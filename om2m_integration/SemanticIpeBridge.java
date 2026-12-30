import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Pure JDK 8 adapter bridging Eclipse OM2M Semantic IPE (Apache Jena SPARQL rows)
 * with CoordinatorClient and ActionDispatcher.
 * Zero third-party JARs and zero non-java.* imports.
 */
public class SemanticIpeBridge {

    private static final Pattern ACTION_FIELD_PATTERN =
            Pattern.compile("\"(?:action|state)\"\\s*:\\s*\"([A-Za-z]+)\"");
    private static final Pattern UNESCAPED_ACTION_PATTERN =
            Pattern.compile("\\\\\"(?:action|state)\\\\\"\\s*:\\s*\\\\\"([A-Za-z]+)\\\\\"");
    private static final Pattern CON_FIELD_PATTERN =
            Pattern.compile("\"con\"\\s*:\\s*\"((?:\\\\.|[^\"])*)\"");

    private final CoordinatorClient client;
    private final ActionDispatcher dispatcher;
    private final String cseBaseUrl;
    private final String cseId;
    private final String cseName;
    private final String actuatorsAe;
    private final String dataContainer;
    private final String origin;

    public SemanticIpeBridge() {
        this(
                new CoordinatorClient(),
                new ActionDispatcher(),
                "http://localhost:8080",
                "in-cse",
                "in-name",
                "Actuators",
                "DATA",
                "admin:admin");
    }

    public SemanticIpeBridge(
            CoordinatorClient client,
            ActionDispatcher dispatcher,
            String cseBaseUrl,
            String cseId,
            String cseName,
            String actuatorsAe,
            String dataContainer,
            String origin) {
        this.client = client;
        this.dispatcher = dispatcher;
        this.cseBaseUrl = cseBaseUrl == null ? "" : cseBaseUrl.replaceAll("/+$", "");
        this.cseId = cseId == null ? "in-cse" : cseId.replaceAll("^/+|/+$", "");
        this.cseName = cseName == null ? "in-name" : cseName.replaceAll("^/+|/+$", "");
        this.actuatorsAe = actuatorsAe == null ? "Actuators" : actuatorsAe.replaceAll("^/+|/+$", "");
        this.dataContainer = dataContainer == null ? "DATA" : dataContainer.replaceAll("^/+|/+$", "");
        this.origin = origin == null ? "admin:admin" : origin;
    }

    /**
     * Converts Apache Jena QuerySolution rows (extracted as Map<String, String>)
     * into CoordinatorClient.TriggeredRule instances.
     */
    public static List<CoordinatorClient.TriggeredRule> fromSparqlRows(List<Map<String, String>> rows) {
        List<CoordinatorClient.TriggeredRule> out = new ArrayList<CoordinatorClient.TriggeredRule>();
        if (rows == null) {
            return out;
        }
        for (Map<String, String> row : rows) {
            if (row == null) {
                continue;
            }
            String ruleId = trimOrNull(row.get("ruleId"));
            String device = trimOrNull(row.get("targetDevice"));
            String action = trimOrNull(row.get("action"));
            if (ruleId == null || device == null || action == null) {
                continue;
            }
            double basePriority = parseDoubleOrDefault(row.get("basePriority"), 0.5);
            Double sensorValue = parseNullableDouble(row.get("sensorValue"));
            Double threshold = parseNullableDouble(row.get("threshold"));
            Double maxDeviation = parseNullableDouble(row.get("maxDeviation"));
            boolean safety = Boolean.parseBoolean(trimOrEmpty(row.get("isSafetyCritical")));

            CoordinatorClient.TriggeredRule rule = new CoordinatorClient.TriggeredRule(
                    ruleId,
                    device,
                    action.toUpperCase(),
                    basePriority,
                    sensorValue,
                    threshold,
                    maxDeviation,
                    safety);

            Double baseWeight = parseNullableDouble(row.get("baseWeight"));
            if (baseWeight != null) {
                rule.baseWeight = baseWeight;
            }
            String boolSensor = trimOrNull(row.get("isBooleanSensor"));
            if (boolSensor != null) {
                rule.isBooleanSensor = Boolean.valueOf(boolSensor);
            }
            out.add(rule);
        }
        return out;
    }

    /**
     * Fetches latest actuator states from {cseBaseUrl}/~/{cseId}/{cseName}/{actuatorsAe}/{device}/{dataContainer}/la.
     * Devices that are unreachable or return 404 default to "OFF".
     */
    public Map<String, CoordinatorClient.DeviceState> fetchLatestDeviceStates(Map<String, Double> ratedPowers) {
        Map<String, CoordinatorClient.DeviceState> states =
                new LinkedHashMap<String, CoordinatorClient.DeviceState>();
        if (ratedPowers == null) {
            return states;
        }
        for (Map.Entry<String, Double> entry : ratedPowers.entrySet()) {
            String device = entry.getKey();
            double powerW = entry.getValue() == null ? 0.0 : entry.getValue().doubleValue();
            String state = fetchLatestActionForDevice(device);
            states.put(device, new CoordinatorClient.DeviceState(state, powerW, 0L));
        }
        return states;
    }

    private String fetchLatestActionForDevice(String device) {
        String cleanDevice = device == null ? "" : device.replaceAll("^/+|/+$", "");
        String endpoint = cseBaseUrl + "/~/" + cseId + "/" + cseName + "/"
                + actuatorsAe + "/" + cleanDevice + "/" + dataContainer + "/la";
        HttpURLConnection conn = null;
        try {
            URL url = new URL(endpoint);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(1000);
            conn.setReadTimeout(1500);
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("X-M2M-Origin", origin);

            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                return "OFF";
            }
            String body = readStream(conn.getInputStream());
            return extractActionFromCinJson(body);
        } catch (IOException ex) {
            return "OFF";
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    static String extractActionFromCinJson(String jsonBody) {
        if (jsonBody == null || jsonBody.trim().isEmpty()) {
            return "OFF";
        }
        Matcher m1 = UNESCAPED_ACTION_PATTERN.matcher(jsonBody);
        if (m1.find()) {
            return m1.group(1).toUpperCase();
        }
        Matcher m2 = ACTION_FIELD_PATTERN.matcher(jsonBody);
        if (m2.find()) {
            return m2.group(1).toUpperCase();
        }
        Matcher conMatcher = CON_FIELD_PATTERN.matcher(jsonBody);
        if (conMatcher.find()) {
            String conVal = conMatcher.group(1).trim().toUpperCase();
            if ("ON".equals(conVal) || "OFF".equals(conVal) || "OPEN".equals(conVal) || "CLOSE".equals(conVal)) {
                return conVal;
            }
        }
        return "OFF";
    }

    /**
     * Calls CoordinatorClient sidecar and dispatches deduplicated actions.
     * On sidecar failure, falls back cleanly by keeping safety-critical rules first
     * without issuing conflicting commands for the same device.
     */
    public CoordinatorClient.CoordinationResponse processAndDispatch(
            List<CoordinatorClient.TriggeredRule> rules,
            Map<String, CoordinatorClient.DeviceState> currentDeviceStates,
            double powerBudgetW,
            long timestamp) throws IOException {

        CoordinatorClient.CoordinationRequest req = new CoordinatorClient.CoordinationRequest();
        req.timestamp = timestamp;
        req.powerBudgetW = powerBudgetW;
        if (currentDeviceStates != null) {
            req.currentDeviceStates.putAll(currentDeviceStates);
        }
        if (rules != null) {
            req.triggeredRules.addAll(rules);
        }

        CoordinatorClient.CoordinationResponse response;
        try {
            response = client.coordinate(req);
        } catch (IOException sidecarError) {
            response = buildSafeFallbackResponse(rules);
        }

        dispatcher.dispatch(response.dispatchCommands, currentDeviceStates, timestamp);
        return response;
    }

    private static CoordinatorClient.CoordinationResponse buildSafeFallbackResponse(
            List<CoordinatorClient.TriggeredRule> rules) {
        CoordinatorClient.CoordinationResponse fallback = new CoordinatorClient.CoordinationResponse();
        Map<String, String> decided = new LinkedHashMap<String, String>();
        if (rules != null) {
            // Pass 1: Safety-critical rules always win
            for (CoordinatorClient.TriggeredRule r : rules) {
                if (r != null && r.isSafetyCritical && r.targetDevice != null && r.action != null) {
                    decided.put(r.targetDevice, r.action.toUpperCase());
                    fallback.selectedRules.add(r.ruleId);
                }
            }
            // Pass 2: Non-conflicting remaining rules
            for (CoordinatorClient.TriggeredRule r : rules) {
                if (r == null || r.isSafetyCritical || r.targetDevice == null || r.action == null) {
                    continue;
                }
                String act = r.action.toUpperCase();
                if (!decided.containsKey(r.targetDevice)) {
                    decided.put(r.targetDevice, act);
                    fallback.selectedRules.add(r.ruleId);
                } else if (decided.get(r.targetDevice).equals(act)) {
                    fallback.selectedRules.add(r.ruleId);
                } else {
                    fallback.rejectedByConflict.add(r.ruleId);
                }
            }
        }
        for (Map.Entry<String, String> entry : decided.entrySet()) {
            fallback.dispatchCommands.add(
                    new CoordinatorClient.DispatchCommand(entry.getKey(), entry.getValue()));
        }
        return fallback;
    }

    private static String readStream(InputStream is) throws IOException {
        if (is == null) {
            return "";
        }
        BufferedReader reader = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8));
        try {
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = reader.readLine()) != null) {
                sb.append(line);
            }
            return sb.toString();
        } finally {
            reader.close();
        }
    }

    private static String trimOrNull(String val) {
        if (val == null) {
            return null;
        }
        String t = val.trim();
        return t.isEmpty() ? null : t;
    }

    private static String trimOrEmpty(String val) {
        return val == null ? "" : val.trim();
    }

    private static double parseDoubleOrDefault(String val, double fallback) {
        Double parsed = parseNullableDouble(val);
        return parsed == null ? fallback : parsed.doubleValue();
    }

    private static Double parseNullableDouble(String val) {
        String t = trimOrNull(val);
        if (t == null) {
            return null;
        }
        return Double.valueOf(t);
    }
}
