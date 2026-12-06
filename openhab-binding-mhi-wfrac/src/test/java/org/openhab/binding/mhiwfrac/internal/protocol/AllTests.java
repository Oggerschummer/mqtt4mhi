/*
 * mhi-wfrac openHAB binding – tests (no framework needed; run by build.sh).
 * Ports the protocol/account tests of mqtt4mhi and runs differential codec vectors generated from the
 * Python implementation (tools/gen_vectors.py).
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

public final class AllTests {
    private static final String MAC = FakeUnit.MAC;
    private static int passed;
    private static final List<String> failures = new ArrayList<>();
    private static Path vectorsFile;

    interface Test {
        void run() throws Exception;
    }

    public static void main(String[] args) {
        vectorsFile = Path.of(args.length > 0 ? args[0] : "src/test/resources/vectors.json");
        Map<String, Test> tests = new LinkedHashMap<>();
        // codec – differential against Python
        tests.put("vectors_decode", AllTests::vectorsDecode);
        tests.put("vectors_encode", AllTests::vectorsEncode);
        tests.put("vectors_setpoint", AllTests::vectorsSetpoint);
        tests.put("vectors_crc", AllTests::vectorsCrc);
        tests.put("vectors_firmware_rule", AllTests::vectorsFirmware);
        // codec – direct
        tests.put("cold_temperatures_decode", AllTests::coldTemperatures);
        tests.put("decode_rejects_short_blobs", AllTests::shortBlobs);
        // client envelope
        tests.put("v2_envelope_only_for_write_commands", AllTests::v2Envelope);
        tests.put("registration_falls_back_to_other_format", AllTests::registrationFallback);
        // device / account management
        tests.put("enroll_v1", AllTests::enrollV1);
        tests.put("enroll_v2", AllTests::enrollV2);
        tests.put("enroll_twice_registers_once", AllTests::enrollTwice);
        tests.put("enroll_without_account_adopts_aws", AllTests::enrollAws);
        tests.put("v2_unit_registered_and_written_in_v2", AllTests::v2UnitWritten);
        tests.put("firmware_update_while_running_switches_to_v2", AllTests::firmwareUpdateV2);
        tests.put("https_refusal_on_write_switches_to_v2", AllTests::httpsRefusal);
        tests.put("refused_write_falls_back_to_aws_and_stays", AllTests::refusedWriteAws);
        tests.put("aws_reads_keep_own_operator_id", AllTests::awsReadsOwnOperator);
        tests.put("firmware_update_leaves_aws_for_v2", AllTests::awsToV2AfterUpdate);
        tests.put("aws_write_refused_with_20_recovers_to_v2", AllTests::awsRefused20);
        tests.put("v2_writes_even_when_registration_refused", AllTests::v2WritesRegistrationRefused);
        tests.put("deregister_v1_deletes_account", AllTests::deregisterV1);
        tests.put("deregister_v2_keeps_shared_account", AllTests::deregisterV2);
        tests.put("deregister_aws_sends_no_delete", AllTests::deregisterAws);
        tests.put("legacy_bus_reports_commanded_values", AllTests::legacyBus);
        tests.put("extended_bus_not_flagged", AllTests::extendedBus);
        tests.put("energy_total_accumulates_and_persists", AllTests::energy);
        tests.put("failure_counter_and_reset", AllTests::offline);
        tests.put("commands_merge_with_current_state", AllTests::commandsMerge);
        tests.put("hvac_mode_changes", AllTests::hvacMode);
        tests.put("v1_learns_operator_when_own_missing", AllTests::learnOperator);
        // network scan host lists (bridge setting scanSubnets)
        tests.put("scan_subnets_cidr_and_single", AllTests::scanSubnets);
        tests.put("scan_subnets_rejects_invalid", AllTests::scanSubnetsInvalid);
        tests.put("scan_subnets_auto_and_default", AllTests::scanSubnetsAuto);
        tests.put("bridge_id_random_hex", AllTests::bridgeId);

        for (Map.Entry<String, Test> t : tests.entrySet()) {
            try {
                t.getValue().run();
                passed++;
                System.out.println("PASS " + t.getKey());
            } catch (Throwable e) {
                failures.add(t.getKey());
                System.out.println("FAIL " + t.getKey() + ": " + e);
                e.printStackTrace(System.out);
            }
        }
        System.out.println(passed + " passed, " + failures.size() + " failed");
        System.exit(failures.isEmpty() ? 0 : 1);
    }

    // ── helpers ──────────────────────────────────────────────────────────────

    static void check(boolean cond, String msg) {
        if (!cond) {
            throw new AssertionError(msg);
        }
    }

    static void eq(Object expected, Object actual, String msg) {
        if (!Objects.equals(expected, actual)) {
            throw new AssertionError(msg + ": expected <" + expected + "> but was <" + actual + ">");
        }
    }

    static final class MapStore implements WfracDevice.Store {
        final Map<String, String> map = new HashMap<>();

        @Override
        public String get(String key) {
            return map.get(key);
        }

        @Override
        public void put(Map<String, String> values) {
            map.putAll(values);
        }
    }

    /** Registered device like mqtt4mhi's registry_yaml(): v1, own-uuid, MAC known. */
    static MapStore registered(String mode, boolean fallback) {
        MapStore s = new MapStore();
        s.map.put(WfracDevice.K_AIRCON_ID, MAC);
        s.map.put(WfracDevice.K_OPERATOR_ID, "own-uuid");
        s.map.put(WfracDevice.K_MAC, MAC);
        if (mode != null) {
            s.map.put(WfracDevice.K_ACCOUNT_MODE, mode);
        }
        s.map.put(WfracDevice.K_ACCOUNT_FALLBACK, Boolean.toString(fallback));
        return s;
    }

    static WfracDevice device(FakeUnit unit, MapStore store) {
        return new WfracDevice(unit, store, MAC, "own-uuid", 1000, "Europe/Berlin");
    }

    static Changes power(boolean on) {
        Changes c = new Changes();
        c.power = on;
        return c;
    }

    static void awsUnit(FakeUnit u) {
        u.mcu = "200";
        u.wireless = "025";
        u.awsOnly = true;
        u.accounts = new ArrayList<>(List.of("app-uuid"));
    }

    static void updateToV2(FakeUnit u, boolean awsOnly) {
        u.mcu = "222";
        u.wireless = "033";
        u.awsOnly = awsOnly;
        u.accounts = new ArrayList<>(List.of(MAC));
    }

    static void assertV2Write(FakeUnit u) {
        JsonObject w = u.last("setAirconStat");
        check(w != null, "no setAirconStat");
        eq("2.0", w.get("apiVer").getAsString(), "apiVer");
        eq(MAC, w.get("operatorId").getAsString(), "operatorId");
        eq(0, w.has("opemode") ? w.get("opemode").getAsInt() : null, "opemode");
    }

    static JsonObject vectors() throws Exception {
        return JsonParser.parseString(Files.readString(vectorsFile)).getAsJsonObject();
    }

    static Object pyValue(JsonElement e) {
        if (e == null || e.isJsonNull()) {
            return null;
        }
        if (e.getAsJsonPrimitive().isBoolean()) {
            return e.getAsBoolean();
        }
        if (e.getAsJsonPrimitive().isNumber()) {
            return e.getAsDouble();
        }
        return e.getAsString();
    }

    static Object num(Number n) {
        return n == null ? null : n.doubleValue();
    }

    // ── codec ────────────────────────────────────────────────────────────────

    static void vectorsDecode() throws Exception {
        JsonArray cases = vectors().getAsJsonArray("decode");
        int n = 0;
        for (JsonElement ce : cases) {
            JsonObject c = ce.getAsJsonObject();
            String blob = c.get("blob").getAsString();
            AirconState s = AirconStatCodec.decode(blob);
            JsonElement exp = c.get("expected");
            if (exp.isJsonNull()) {
                check(s == null, "expected no state for " + blob);
                n++;
                continue;
            }
            if (exp.isJsonPrimitive()) {
                check(s != null, "expected a state for " + blob);
                n++;
                continue;
            }
            JsonObject e = exp.getAsJsonObject();
            String ctx = " blob=" + blob;
            eq(pyValue(e.get("power")), s.power, "power" + ctx);
            eq(pyValue(e.get("mode")), s.mode, "mode" + ctx);
            eq(pyValue(e.get("fan")), s.fan, "fan" + ctx);
            eq(pyValue(e.get("target_temperature")), s.targetTemperature, "target" + ctx);
            eq(pyValue(e.get("vane_vertical")), s.vaneVertical, "vaneV" + ctx);
            eq(pyValue(e.get("vane_horizontal")), s.vaneHorizontal, "vaneH" + ctx);
            eq(pyValue(e.get("auto_3d")), s.auto3d, "3d" + ctx);
            eq(pyValue(e.get("error_code")), s.errorCode, "error" + ctx);
            eq(pyValue(e.get("model_nr")), (double) s.modelNr, "model" + ctx);
            eq(pyValue(e.get("vacant")), s.vacant, "vacant" + ctx);
            eq(pyValue(e.get("current_temperature")), num(s.indoorTemperature), "indoor" + ctx);
            eq(pyValue(e.get("outdoor_temperature")), num(s.outdoorTemperature), "outdoor" + ctx);
            eq(pyValue(e.get("energy_run_kwh")), num(s.energyRunKwh), "energy" + ctx);
            eq(pyValue(e.get("_byte12")), num(s.byte12), "byte12" + ctx);
            n++;
        }
        check(n > 500, "too few decode vectors: " + n);
    }

    static void vectorsEncode() throws Exception {
        int n = 0;
        for (JsonElement ce : vectors().getAsJsonArray("encode")) {
            JsonObject c = ce.getAsJsonObject();
            JsonObject st = c.getAsJsonObject("state");
            AirconState s = new AirconState();
            s.power = st.get("power").getAsBoolean();
            s.mode = st.get("mode").getAsString();
            s.fan = st.get("fan").getAsString();
            s.vaneVertical = st.get("vane_vertical").getAsString();
            s.vaneHorizontal = st.get("vane_horizontal").getAsString();
            s.targetTemperature = st.get("target_temperature").getAsDouble();
            s.auto3d = st.get("auto_3d").getAsBoolean();
            eq(c.get("expected").getAsString(), AirconStatCodec.encode(s), "encode " + st);
            n++;
        }
        check(n > 500, "too few encode vectors");
    }

    static void vectorsSetpoint() throws Exception {
        for (JsonElement ce : vectors().getAsJsonArray("setpoint")) {
            JsonObject c = ce.getAsJsonObject();
            double v = c.get("value").getAsDouble();
            eq(c.get("expected").getAsDouble(), AirconStatCodec.setpoint(v), "setpoint " + v);
        }
    }

    static void vectorsCrc() throws Exception {
        for (JsonElement ce : vectors().getAsJsonArray("crc")) {
            JsonObject c = ce.getAsJsonObject();
            JsonArray a = c.getAsJsonArray("data");
            int[] d = new int[a.size()];
            for (int i = 0; i < d.length; i++) {
                d[i] = a.get(i).getAsInt();
            }
            eq(c.get("expected").getAsInt(), AirconStatCodec.crc16ccitt(d), "crc");
        }
    }

    static void vectorsFirmware() throws Exception {
        for (JsonElement ce : vectors().getAsJsonArray("firmware")) {
            JsonObject c = ce.getAsJsonObject();
            Integer model = c.get("model").isJsonNull() ? null : c.get("model").getAsInt();
            Firmware fw = new Firmware("WF-RAC", c.get("wireless").getAsString(), c.get("mcu").getAsString());
            eq(c.get("expected").getAsString(), fw.accountMode(model).id(), "rule " + c);
        }
    }

    static void coldTemperatures() {
        // raw bytes below 128 index the low end of the tables (1.0.1 IndexError regression)
        String b = FakeUnit.stateBlob(0x09, 0x07, 44, 0, 0, 1, null);
        AirconState s = AirconStatCodec.decode(b);
        check(s != null && s.indoorTemperature != null && s.outdoorTemperature != null, "temps decoded");
    }

    static void shortBlobs() {
        check(AirconStatCodec.decode("") == null, "empty");
        check(AirconStatCodec.decode("AAAA") == null, "short");
        check(AirconStatCodec.decode("!!!") == null, "invalid b64");
    }

    // ── client envelope ──────────────────────────────────────────────────────

    static void v2Envelope() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "142";
        WfracClient c = new WfracClient(u, MAC, "own-uuid", 1000);
        c.accountMode = AccountMode.V2;
        c.mac = MAC;
        c.getStatus();
        c.setStatus(MAC, AirconStatCodec.encode(new AirconState()));
        JsonObject read = u.last("getAirconStat");
        eq("1.0", read.get("apiVer").getAsString(), "read apiVer");
        eq("own-uuid", read.get("operatorId").getAsString(), "read operatorId");
        check(!read.has("opemode"), "no opemode on read");
        assertV2Write(u);
    }

    static void registrationFallback() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "142"; // V2 unit
        WfracClient c = new WfracClient(u, MAC, "own-uuid", 1000);
        c.mac = MAC;
        c.accountMode = AccountMode.V1;
        WfracClient.Registration r = c.register(MAC, "Europe/Berlin");
        eq(0, r.code, "code");
        eq(AccountMode.V2, r.mode, "mode");
        check(r.fallback, "fallback");
        eq(AccountMode.V2, c.accountMode, "client stays on V2");
    }

    // ── device ───────────────────────────────────────────────────────────────

    static void enrollV1() throws Exception {
        FakeUnit u = new FakeUnit();
        MapStore s = new MapStore();
        WfracDevice d = new WfracDevice(u, s, "", "own-uuid", 1000, "Europe/Berlin");
        check(!d.isEnrolled(), "not enrolled before");
        d.enroll();
        check(d.isEnrolled(), "enrolled");
        eq(AccountMode.V1, d.accountMode(), "mode");
        check(u.accounts.contains("own-uuid"), "account registered");
        eq(MAC, s.map.get(WfracDevice.K_AIRCON_ID), "airconId stored");
        eq("v1", s.map.get(WfracDevice.K_ACCOUNT_MODE), "mode stored");
        eq("131", s.map.get(WfracDevice.K_MCU), "mcu stored");
        d.apply(power(true));
        check(!u.sets.isEmpty(), "write accepted");
        eq("own-uuid", u.last("setAirconStat").get("operatorId").getAsString(), "v1 write operator");
    }

    static void enrollTwice() throws Exception {
        FakeUnit u = new FakeUnit();
        WfracDevice d = new WfracDevice(u, new MapStore(), "", "own-uuid", 1000, "Europe/Berlin");
        d.enroll();
        d.enroll();
        eq(1, u.commands("updateAccountInfo").size(), "one registration");
    }

    static void enrollV2() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "222";
        u.wireless = "033";
        MapStore s = new MapStore();
        WfracDevice d = new WfracDevice(u, s, "", "own-uuid", 1000, "Europe/Berlin");
        d.enroll();
        eq(AccountMode.V2, d.accountMode(), "mode");
        check(!d.accountFallback(), "no fallback");
        check(u.accounts.contains(MAC), "MAC account");
        d.apply(power(true));
        assertV2Write(u);
    }

    static void enrollAws() throws Exception {
        FakeUnit u = new FakeUnit();
        awsUnit(u);
        MapStore s = new MapStore();
        WfracDevice d = new WfracDevice(u, s, "", "own-uuid", 1000, "Europe/Berlin");
        d.enroll();
        eq(AccountMode.AWS, d.accountMode(), "mode");
        Changes c = new Changes();
        c.targetTemperature = 23.0;
        WfracDevice.PollResult r = d.apply(c);
        JsonObject w = u.last("setAirconStat");
        eq("1.0", w.get("apiVer").getAsString(), "apiVer");
        eq("aws", w.get("operatorId").getAsString(), "operatorId");
        eq(46, u.c4, "c4");
        eq(23.0, r.state.targetTemperature, "target");
    }

    static void v2UnitWritten() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "142";
        MapStore s = registered(null, false);
        WfracDevice d = device(u, s);
        d.poll();
        d.apply(power(true));
        assertV2Write(u);
        eq("v2", s.map.get(WfracDevice.K_ACCOUNT_MODE), "stored");
    }

    static void firmwareUpdateV2() throws Exception {
        FakeUnit u = new FakeUnit();
        WfracDevice d = device(u, registered("v1", false));
        d.poll();
        u.mcu = "142";
        d.poll();
        eq(AccountMode.V2, d.accountMode(), "mode");
        check(u.accounts.contains(MAC), "MAC registered");
    }

    static void httpsRefusal() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "222";
        u.httpsRefusal = true;
        WfracDevice d = device(u, registered("v1", true));
        d.apply(power(true));
        eq(AccountMode.V2, d.accountMode(), "mode");
        check(!u.sets.isEmpty(), "write done");
    }

    static void refusedWriteAws() throws Exception {
        FakeUnit u = new FakeUnit();
        awsUnit(u);
        WfracDevice d = device(u, registered("v1", false));
        d.apply(power(true));
        eq(AccountMode.AWS, d.accountMode(), "mode");
        check(!u.sets.isEmpty(), "write done");
        eq("aws", u.last("setAirconStat").get("operatorId").getAsString(), "op");
        d.poll();
        eq(AccountMode.AWS, d.accountMode(), "stays aws");
        d.apply(power(false));
        eq("aws", u.last("setAirconStat").get("operatorId").getAsString(), "op 2");
    }

    static void awsReadsOwnOperator() throws Exception {
        FakeUnit u = new FakeUnit();
        awsUnit(u);
        WfracDevice d = device(u, registered("aws", true));
        d.poll();
        check(!"aws".equals(u.last("getAirconStat").get("operatorId").getAsString()), "read not as aws");
    }

    static void awsToV2AfterUpdate() throws Exception {
        FakeUnit u = new FakeUnit();
        awsUnit(u);
        MapStore s = registered("aws", true);
        WfracDevice d = device(u, s);
        d.poll(); // stores 025/200
        eq(AccountMode.AWS, d.accountMode(), "aws first");
        updateToV2(u, false);
        d.poll();
        eq(AccountMode.V2, d.accountMode(), "v2 after update");
        check(!d.accountFallback(), "fallback cleared");
        eq("v2", s.map.get(WfracDevice.K_ACCOUNT_MODE), "stored");
        Changes c = new Changes();
        c.targetTemperature = 23.0;
        d.apply(c);
        assertV2Write(u);
        eq(46, u.c4, "c4");
    }

    static void awsRefused20() throws Exception {
        FakeUnit u = new FakeUnit();
        updateToV2(u, false);
        WfracDevice d = device(u, registered("aws", true));
        d.apply(power(true));
        eq(AccountMode.V2, d.accountMode(), "mode");
        check(!u.sets.isEmpty(), "write done");
        assertV2Write(u);
    }

    static void v2WritesRegistrationRefused() throws Exception {
        FakeUnit u = new FakeUnit();
        updateToV2(u, true);
        WfracDevice d = device(u, registered("aws", true));
        d.apply(power(true));
        eq(AccountMode.V2, d.accountMode(), "mode");
        check(!u.sets.isEmpty(), "write done");
        assertV2Write(u);
        d.apply(power(false));
        assertV2Write(u);
    }

    static void deregisterV1() throws Exception {
        FakeUnit u = new FakeUnit();
        u.accounts.add("own-uuid");
        WfracDevice d = device(u, registered("v1", false));
        d.poll();
        d.deregister();
        check(!u.accounts.contains("own-uuid"), "account deleted");
    }

    static void deregisterV2() throws Exception {
        FakeUnit u = new FakeUnit();
        u.mcu = "142";
        u.accounts.add(MAC);
        WfracDevice d = device(u, registered("v2", false));
        d.deregister();
        check(u.accounts.contains(MAC), "shared account kept");
        check(u.commands("deleteAccountInfo").isEmpty(), "no delete sent");
    }

    static void deregisterAws() throws Exception {
        FakeUnit u = new FakeUnit();
        awsUnit(u);
        WfracDevice d = device(u, registered("aws", true));
        d.deregister();
        check(u.commands("deleteAccountInfo").isEmpty(), "no delete sent");
    }

    static void legacyBus() throws Exception {
        FakeUnit u = new FakeUnit();
        u.legacyBus = true;
        u.accounts.add("own-uuid");
        WfracDevice d = device(u, registered("v1", false));
        d.poll();
        Changes c = new Changes();
        c.vaneHorizontal = "left";
        c.auto3d = true;
        d.apply(c); // includes a poll (1st mismatch)
        WfracDevice.PollResult r = d.poll(); // 2nd mismatch -> legacy
        check(d.byte12Legacy(), "legacy detected");
        eq("left", r.state.vaneHorizontal, "vaneH reported from command");
        check(r.state.auto3d, "3d reported from command");
        Changes t = new Changes();
        t.targetTemperature = 22.0;
        d.apply(t);
        byte[] last = u.sets.get(u.sets.size() - 1);
        eq(0x0E, last[12] & 0x0F, "LR left + 3D on re-sent");
        eq(0x10, last[11] & 0xFF, "LR position left");
    }

    static void extendedBus() throws Exception {
        FakeUnit u = new FakeUnit();
        u.accounts.add("own-uuid");
        WfracDevice d = device(u, registered("v1", false));
        d.poll();
        Changes c = new Changes();
        c.vaneHorizontal = "left";
        c.auto3d = true;
        d.apply(c);
        d.poll();
        d.poll();
        check(!d.byte12Legacy(), "not legacy");
    }

    static void energy() throws Exception {
        FakeUnit u = new FakeUnit();
        MapStore s = registered("v1", false);
        WfracDevice d = device(u, s);
        WfracDevice.PollResult r = null;
        for (double v : new double[] { 1.0, 1.0, 2.5, 3.0, 0.25, 0.75 }) {
            u.energy = v;
            r = d.poll();
        }
        eq(2.75, r.energyTotalKwh, "total");
        eq(0.75, r.state.energyRunKwh, "run");
        WfracDevice d2 = device(u, s); // restart: values from the store
        u.energy = 1.25;
        eq(3.25, d2.poll().energyTotalKwh, "total after restart");
    }

    static void offline() throws Exception {
        FakeUnit u = new FakeUnit();
        WfracDevice d = device(u, registered("v1", false));
        d.poll();
        u.fail = true;
        for (int i = 0; i < 3; i++) {
            try {
                d.poll();
                check(false, "should fail");
            } catch (java.io.IOException e) {
                // expected
            }
        }
        eq(3, d.consecutiveFailures(), "failures");
        u.fail = false;
        d.poll();
        eq(0, d.consecutiveFailures(), "reset");
    }

    static void commandsMerge() throws Exception {
        FakeUnit u = new FakeUnit();
        u.accounts.add("own-uuid");
        // unit: heat (0x10) + running (0x01), fan medium, 22 °C
        u.c2 = 0x11;
        u.c3 = 0x02;
        u.c4 = 44;
        WfracDevice d = device(u, registered("v1", false));
        Changes c = new Changes();
        c.fan = "high";
        Changes c2 = new Changes();
        c2.targetTemperature = 21.5;
        c.merge(c2);
        WfracDevice.PollResult r = d.apply(c);
        eq("heat", r.state.mode, "mode kept");
        check(r.state.power, "power kept");
        eq("high", r.state.fan, "fan changed");
        eq(21.5, r.state.targetTemperature, "target changed");
        eq(1, u.sets.size(), "one write for merged changes");
    }

    static void hvacMode() {
        Changes c = new Changes();
        c.hvacMode("off");
        eq(Boolean.FALSE, c.power, "off");
        c = new Changes();
        c.hvacMode("cool");
        eq(Boolean.TRUE, c.power, "on");
        eq("cool", c.mode, "cool");
        try {
            new Changes().hvacMode("boost");
            check(false, "invalid accepted");
        } catch (IllegalArgumentException e) {
            // expected
        }
    }

    static void learnOperator() throws Exception {
        FakeUnit u = new FakeUnit(); // accounts: app-uuid only, own-uuid unknown
        MapStore s = registered("v1", false);
        WfracDevice d = device(u, s);
        d.poll();
        eq("app-uuid", d.operatorId(), "learned");
        eq("app-uuid", s.map.get(WfracDevice.K_OPERATOR_ID), "stored");
    }

    static void scanSubnets() {
        List<String> h = org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner
                .hostsFor("192.168.1.32/28, 192.168.1.20");
        eq(15, h.size(), "14 hosts of /28 plus one single address");
        eq("192.168.1.33", h.get(0), "first host");
        eq("192.168.1.46", h.get(13), "last host");
        eq("192.168.1.20", h.get(14), "single address");
        eq(4094, org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.hostsFor("10.0.0.0/20").size(),
                "/20");
        eq(List.of("10.0.0.7"), org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.hostsFor("10.0.0.7/32"),
                "/32");
    }

    static void scanSubnetsInvalid() {
        for (String bad : new String[] { "192.168.0.0/16", "192.168.0.300", "abc", "192.168.0.0/x",
                "10.0.0.0/20,10.0.16.0/20" }) {
            try {
                org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.hostsFor(bad);
                check(false, "accepted: " + bad);
            } catch (IllegalArgumentException e) {
                // expected
            }
        }
    }

    static void scanSubnetsAuto() {
        List<String> local = org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.localHosts();
        List<String> auto = org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.hostsFor("auto, 10.0.0.7");
        check(auto.containsAll(local), "auto contains the local networks");
        check(auto.contains("10.0.0.7"), "plus the listed address");
        eq(local, org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner.hostsFor(""), "empty = auto");
        List<String> dflt = org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner
                .hostsFor(org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.DEFAULT_SCAN_SUBNETS);
        check(dflt.contains("192.168.0.50") && dflt.contains("192.168.1.20"), "default covers 192.168.0/1.x");
    }

    static void bridgeId() {
        String a = org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracBridgeDiscoveryService.newId();
        String b = org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracBridgeDiscoveryService.newId();
        check(a.matches("[0-9a-f]{10}"), "10 hex digits: " + a);
        check(!a.equals(b), "random");
        check(org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracBridgeDiscoveryService.isValidId("WFRACbridge"),
                "custom ID valid");
        check(!org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracBridgeDiscoveryService.isValidId("a:b"),
                "colon invalid");
    }
}
