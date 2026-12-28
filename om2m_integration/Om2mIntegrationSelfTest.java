import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Pure JDK 8 self-test for CoordinatorClient and ActionDispatcher.
 * Run with:
 *   javac om2m_integration/*.java
 *   java -cp om2m_integration Om2mIntegrationSelfTest          (offline unit checks)
 *   java -cp om2m_integration Om2mIntegrationSelfTest --live   (live POST to localhost:8000)
 */
public class Om2mIntegrationSelfTest {

    public static void main(String[] args) throws Exception {
        testJsonRoundTrip();
        testActionDispatcherDedupAndNoOp();
        System.out.println("[PASS] Pure Java 8 JSON + ActionDispatcher self-tests passed.");

        if (args.length > 0 && "--live".equals(args[0])) {
            testLiveSidecarScenarios();
            System.out.println("[PASS] Live Java 8 -> FastAPI sidecar end-to-end checks passed.");
        }
    }

    private static void testJsonRoundTrip() {
        String sample = "{"
                + "\"decision_latency_ms\":1.25,"
                + "\"total_allocated_power_w\":2300.0,"
                + "\"selected_rules\":[\"R1\",\"R2\",\"R4\"],"
                + "\"rejected_by_conflict\":[],"
                + "\"queued_by_resource\":[\"R3\",\"R5\"],"
                + "\"dispatch_commands\":[{\"target_device\":\"AC\",\"action\":\"ON\"},{\"target_device\":\"Lamp\",\"action\":\"ON\"}]"
                + "}";
        CoordinatorClient.CoordinationResponse r = CoordinatorClient.parseResponse(sample);
        assertTrue(Math.abs(r.totalAllocatedPowerW - 2300.0) < 1e-6, "Power mismatch");
        assertTrue(r.selectedRules.equals(Arrays.asList("R1", "R2", "R4")), "Selected mismatch");
        assertTrue(r.queuedByResource.equals(Arrays.asList("R3", "R5")), "Queued mismatch");
        assertTrue(r.dispatchCommands.size() == 2, "Dispatch count mismatch");
    }

    private static void testActionDispatcherDedupAndNoOp() throws Exception {
        final List<String> sent = new ArrayList<String>();
        ActionDispatcher dispatcher = new ActionDispatcher(new ActionDispatcher.CinSender() {
            @Override
            public int sendCin(String targetDevice, String action, long timestamp) {
                sent.add(targetDevice + ":" + action);
                return 201;
            }
        });

        Map<String, CoordinatorClient.DeviceState> states = new LinkedHashMap<String, CoordinatorClient.DeviceState>();
        states.put("AC", new CoordinatorClient.DeviceState("ON", 1500.0, 1000L));
        states.put("Lamp", new CoordinatorClient.DeviceState("OFF", 300.0, 1000L));

        List<CoordinatorClient.DispatchCommand> cmds = Arrays.asList(
                new CoordinatorClient.DispatchCommand("AC", "OFF"),
                new CoordinatorClient.DispatchCommand("AC", "OFF"),
                new CoordinatorClient.DispatchCommand("Lamp", "OFF")
        );

        List<CoordinatorClient.DispatchCommand> actual = dispatcher.dispatch(cmds, states, 1005L);
        assertTrue(sent.size() == 1, "Expected 1 deduplicated HTTP POST, got " + sent);
        assertTrue("AC:OFF".equals(sent.get(0)), "Expected AC:OFF, got " + sent.get(0));
        assertTrue(actual.size() == 1, "Expected 1 dispatched command");
        assertTrue("OFF".equals(states.get("AC").state), "Expected AC state updated to OFF");
    }

    private static void testLiveSidecarScenarios() throws Exception {
        CoordinatorClient client = new CoordinatorClient();

        // Scenario A: Lab 7 Semantic Conflict
        CoordinatorClient.CoordinationRequest reqA = new CoordinatorClient.CoordinationRequest();
        reqA.timestamp = 1733804254L;
        reqA.powerBudgetW = 3000.0;
        reqA.currentDeviceStates.put("AC", new CoordinatorClient.DeviceState("ON", 1500.0, 1733803000L));
        reqA.currentDeviceStates.put("Lamp", new CoordinatorClient.DeviceState("OFF", 300.0, 1733803000L));

        CoordinatorClient.TriggeredRule a1 = new CoordinatorClient.TriggeredRule("R1", "AC", "ON", 0.65, 32.0, 30.0, 10.0, false);
        a1.baseWeight = 5.0; a1.referenceUrgency = 0.2;
        CoordinatorClient.TriggeredRule a2 = new CoordinatorClient.TriggeredRule("R2", "AC", "OFF", 0.55, 0.0, 1.0, 1.0, false);
        a2.baseWeight = 4.0; a2.isBooleanSensor = Boolean.TRUE;
        CoordinatorClient.TriggeredRule a3 = new CoordinatorClient.TriggeredRule("R3", "AC", "OFF", 1.00, 3200.0, 3000.0, 1000.0, true);
        a3.baseWeight = 8.0; a3.referenceUrgency = 0.2;
        CoordinatorClient.TriggeredRule a4 = new CoordinatorClient.TriggeredRule("R4", "AC", "ON", 0.70, 85.0, 70.0, 30.0, false);
        a4.baseWeight = 7.0; a4.referenceUrgency = 0.5;
        CoordinatorClient.TriggeredRule a5 = new CoordinatorClient.TriggeredRule("R5", "Lamp", "ON", 0.60, 1.0, 0.5, 1.0, false);
        a5.baseWeight = 3.0; a5.isBooleanSensor = Boolean.TRUE;
        reqA.triggeredRules.addAll(Arrays.asList(a1, a2, a3, a4, a5));

        CoordinatorClient.CoordinationResponse resA = client.coordinate(reqA);
        Set<String> selA = new HashSet<String>(resA.selectedRules);
        assertTrue(selA.equals(new HashSet<String>(Arrays.asList("R2", "R3", "R5"))), "Scenario A selected mismatch: " + selA);
        assertTrue(resA.dispatchCommands.size() == 2, "Scenario A expected 2 deduplicated commands, got " + resA.dispatchCommands.size());

        // Scenario B: Smart Classroom 3,000 W Budget & Tie-Break
        CoordinatorClient.CoordinationRequest reqB = new CoordinatorClient.CoordinationRequest();
        reqB.timestamp = 1733804254L;
        reqB.powerBudgetW = 3000.0;
        reqB.currentDeviceStates.put("AC", new CoordinatorClient.DeviceState("OFF", 1500.0, 1733800000L));
        reqB.currentDeviceStates.put("Ventilation", new CoordinatorClient.DeviceState("OFF", 500.0, 1733800000L));
        reqB.currentDeviceStates.put("Dehumidifier", new CoordinatorClient.DeviceState("OFF", 800.0, 1733800000L));
        reqB.currentDeviceStates.put("Lamp", new CoordinatorClient.DeviceState("OFF", 300.0, 1733800000L));
        reqB.currentDeviceStates.put("WaterHeater", new CoordinatorClient.DeviceState("OFF", 1200.0, 1733800000L));

        CoordinatorClient.TriggeredRule b1 = new CoordinatorClient.TriggeredRule("R1", "AC", "ON", 0.80, 33.0, 26.0, 10.0, false);
        b1.baseWeight = 9.0; b1.referenceUrgency = 0.7;
        CoordinatorClient.TriggeredRule b2 = new CoordinatorClient.TriggeredRule("R2", "Ventilation", "ON", 0.85, 1100.0, 800.0, 600.0, false);
        b2.baseWeight = 8.0; b2.referenceUrgency = 0.5;
        CoordinatorClient.TriggeredRule b3 = new CoordinatorClient.TriggeredRule("R3", "Dehumidifier", "ON", 0.65, 78.0, 65.0, 26.0, false);
        b3.baseWeight = 6.0; b3.referenceUrgency = 0.5;
        CoordinatorClient.TriggeredRule b4 = new CoordinatorClient.TriggeredRule("R4", "Lamp", "ON", 0.60, 1.0, 0.5, 1.0, false);
        b4.baseWeight = 7.0; b4.isBooleanSensor = Boolean.TRUE;
        CoordinatorClient.TriggeredRule b5 = new CoordinatorClient.TriggeredRule("R5", "WaterHeater", "ON", 0.35, 48.0, 55.0, 20.0, false);
        b5.baseWeight = 3.0; b5.referenceUrgency = 0.35;
        reqB.triggeredRules.addAll(Arrays.asList(b1, b2, b3, b4, b5));

        CoordinatorClient.CoordinationResponse resB = client.coordinate(reqB);
        Set<String> selB = new HashSet<String>(resB.selectedRules);
        assertTrue(selB.equals(new HashSet<String>(Arrays.asList("R1", "R2", "R4"))), "Scenario B selected mismatch: " + selB);
        assertTrue(Math.abs(resB.totalAllocatedPowerW - 2300.0) < 1e-6, "Scenario B expected 2300 W, got " + resB.totalAllocatedPowerW);
        assertTrue(new HashSet<String>(resB.queuedByResource).equals(new HashSet<String>(Arrays.asList("R3", "R5"))),
                "Scenario B queued mismatch: " + resB.queuedByResource);

        // Stateful Persistent Queue Check: advance +10 min and release AC (1,500 W freed)
        resetSidecar();
        reqB.timestamp = 1733805000L;
        CoordinatorClient.CoordinationResponse q1 = client.coordinate(reqB);
        assertTrue(new HashSet<String>(q1.selectedRules).equals(new HashSet<String>(Arrays.asList("R1", "R2", "R4"))),
                "Stateful step 1 selected mismatch: " + q1.selectedRules);
        assertTrue(new HashSet<String>(q1.queuedByResource).equals(new HashSet<String>(Arrays.asList("R3", "R5"))),
                "Stateful step 1 queued mismatch: " + q1.queuedByResource);

        CoordinatorClient.CoordinationRequest q2Req = new CoordinatorClient.CoordinationRequest();
        q2Req.timestamp = 1733805600L;
        q2Req.powerBudgetW = 3000.0;
        q2Req.currentDeviceStates.put("AC", new CoordinatorClient.DeviceState("OFF", 1500.0, 1733805600L));
        q2Req.currentDeviceStates.put("Ventilation", new CoordinatorClient.DeviceState("ON", 500.0, 1733805000L));
        q2Req.currentDeviceStates.put("Dehumidifier", new CoordinatorClient.DeviceState("OFF", 800.0, 1733800000L));
        q2Req.currentDeviceStates.put("Lamp", new CoordinatorClient.DeviceState("ON", 300.0, 1733805000L));
        q2Req.currentDeviceStates.put("WaterHeater", new CoordinatorClient.DeviceState("OFF", 1200.0, 1733800000L));
        CoordinatorClient.CoordinationResponse q2 = client.coordinate(q2Req);
        assertTrue(new HashSet<String>(q2.selectedRules).equals(new HashSet<String>(Arrays.asList("R3", "R5"))),
                "Stateful step 2 expected queued {R3, R5}, got " + q2.selectedRules);
        assertTrue(Math.abs(q2.totalAllocatedPowerW - 2800.0) < 1e-6,
                "Stateful step 2 expected 2800 W, got " + q2.totalAllocatedPowerW);
        assertTrue(q2.queuedByResource.isEmpty(), "Stateful step 2 queue should be empty");
    }

    private static void resetSidecar() throws Exception {
        java.net.URL url = new java.net.URL("http://localhost:8000/api/v1/reset");
        java.net.HttpURLConnection conn = (java.net.HttpURLConnection) url.openConnection();
        try {
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(1500);
            conn.setReadTimeout(1500);
            int status = conn.getResponseCode();
            assertTrue(status >= 200 && status < 300, "Reset endpoint returned HTTP " + status);
        } finally {
            conn.disconnect();
        }
    }

    private static void assertTrue(boolean cond, String msg) {
        if (!cond) {
            throw new AssertionError("Assertion failed: " + msg);
        }
    }
}
