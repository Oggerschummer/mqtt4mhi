/*
 * mhi-wfrac openHAB binding. Ported from mqtt4mhi (bridge.py 2.1.2).
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import java.io.IOException;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.locks.ReentrantLock;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.gson.JsonObject;

/**
 * One WF-RAC unit: enrolment, account management (V1 / V2 / aws, firmware rule, fallbacks),
 * polling and commands. Independent of openHAB so it can be tested with a simulated unit.
 *
 * All public methods are serialised by an internal lock.
 */
@NonNullByDefault
public class WfracDevice {
    /** Keys of the persisted device data. */
    public static final String K_AIRCON_ID = "airconId";
    public static final String K_OPERATOR_ID = "operatorId";
    public static final String K_MAC = "macAddress";
    public static final String K_ACCOUNT_MODE = "accountMode";
    public static final String K_ACCOUNT_FALLBACK = "accountFallback";
    public static final String K_FIRM_TYPE = "firmType";
    public static final String K_WIRELESS = "firmwareWireless";
    public static final String K_MCU = "firmwareMcu";
    public static final String K_ENERGY_TOTAL = "energyTotalKwh";
    public static final String K_ENERGY_RUN_LAST = "energyRunLastKwh";
    public static final String K_VANE_H_CMD = "vaneHorizontalCmd";
    public static final String K_AUTO_3D_CMD = "auto3dCmd";
    public static final String K_BYTE12_LEGACY = "byte12Legacy";

    /** A device is reported offline after this many failed polls in a row. */
    public static final int UNREACHABLE_POLLS = 3;
    /** Request timeout while offline, so a dead unit does not block for long. */
    static final int OFFLINE_TIMEOUT_MS = 3000;

    /** Persistence of device data (thing properties in openHAB). */
    public interface Store {
        @Nullable
        String get(String key);

        void put(Map<String, String> values);
    }

    /** One successful poll. */
    public static final class PollResult {
        public final JsonObject raw;
        public final @Nullable AirconState state; // null if the answer carried no state blob
        public final Firmware firmware;
        public final double energyTotalKwh;

        PollResult(JsonObject raw, @Nullable AirconState state, Firmware firmware, double energyTotalKwh) {
            this.raw = raw;
            this.state = state;
            this.firmware = firmware;
            this.energyTotalKwh = energyTotalKwh;
        }
    }

    private final Logger logger = LoggerFactory.getLogger(WfracDevice.class);
    private final ReentrantLock lock = new ReentrantLock();
    private final WfracClient client;
    private final Store store;
    private final String timezone;
    private final int timeoutMs;

    // Written under the lock; volatile because the getters are also read without it (status, raw channel).
    private volatile String airconId;
    private volatile @Nullable AccountMode accountMode; // null = not determined yet
    private volatile boolean accountFallback;
    private volatile String mac;
    private volatile int consecutiveFailures;
    private @Nullable AirconState lastState;
    private double energyTotalKwh;
    private @Nullable Double energyRunLastKwh;
    private String vaneHorizontalCmd = "";
    private @Nullable Boolean auto3dCmd;
    private volatile boolean byte12Legacy;
    private int byte12Mismatches;
    private volatile @Nullable JsonObject lastCommandDebug; // null until the first command

    public WfracDevice(WfracTransport transport, Store store, String airconId, String operatorId, int timeoutMs,
            String timezone) {
        this.store = store;
        this.timezone = timezone;
        this.timeoutMs = timeoutMs;
        String storedId = nz(store.get(K_AIRCON_ID));
        this.airconId = storedId.isEmpty() ? airconId : storedId;
        String storedOp = nz(store.get(K_OPERATOR_ID));
        String op = storedOp.isEmpty() ? operatorId : storedOp;
        this.mac = nz(store.get(K_MAC));
        AccountMode storedMode = AccountMode.parse(store.get(K_ACCOUNT_MODE));
        this.accountMode = storedMode;
        this.accountFallback = Boolean.parseBoolean(store.get(K_ACCOUNT_FALLBACK));
        this.energyTotalKwh = parseDouble(store.get(K_ENERGY_TOTAL), 0.0);
        String last = store.get(K_ENERGY_RUN_LAST);
        this.energyRunLastKwh = nz(last).isEmpty() ? null : parseDouble(last, 0.0);
        this.vaneHorizontalCmd = nz(store.get(K_VANE_H_CMD));
        String a3 = nz(store.get(K_AUTO_3D_CMD));
        this.auto3dCmd = a3.isEmpty() ? null : "on".equals(a3);
        this.byte12Legacy = Boolean.parseBoolean(store.get(K_BYTE12_LEGACY));

        this.client = new WfracClient(transport, this.airconId.isEmpty() ? "probe" : this.airconId, op, timeoutMs);
        this.client.mac = this.mac;
        this.client.accountMode = storedMode != null ? storedMode : AccountMode.V1;
        if (!op.equals(store.get(K_OPERATOR_ID))) {
            store.put(Map.of(K_OPERATOR_ID, op));
        }
    }

    // ── accessors ─────────────────────────────────────────────────────────────

    public String airconId() {
        return airconId;
    }

    public @Nullable AccountMode accountMode() {
        return accountMode;
    }

    public boolean accountFallback() {
        return accountFallback;
    }

    public String mac() {
        return mac;
    }

    public String operatorId() {
        return client.operatorId;
    }

    public int consecutiveFailures() {
        return consecutiveFailures;
    }

    public boolean byte12Legacy() {
        return byte12Legacy;
    }

    /** Changes, result and blob of the last command (for the raw debug channel), or null. */
    public @Nullable JsonObject lastCommandDebug() {
        JsonObject d = lastCommandDebug;
        return d == null ? null : d.deepCopy();
    }

    public boolean isEnrolled() {
        return accountMode != null && !airconId.isEmpty();
    }

    // ── enrolment ─────────────────────────────────────────────────────────────

    /**
     * Registers with the unit (first start of a thing). Determines airconId and MAC, applies the
     * firmware rule, registers (one try in the other format). If the unit refuses every registration
     * (WF-RAC-HTTPS 025/200), the device is adopted in account mode "aws".
     */
    public void enroll() throws IOException {
        lock.lock();
        try {
            if (isEnrolled()) {
                return; // enrolled by a concurrent caller meanwhile
            }
            JsonObject info = client.getDeviceInfo();
            String id = WfracClient.airconId(info);
            String m = WfracClient.mac(info);
            if (id.isEmpty()) {
                id = WfracClient.airconId(client.getStatus());
            }
            if (id.isEmpty()) {
                id = airconId;
            }
            if (id.isEmpty()) {
                throw new IOException("unit returned no airconId");
            }
            airconId = id;
            mac = m.isEmpty() ? id : m;
            client.deviceId = id;
            client.mac = mac;

            JsonObject raw = client.getStatus();
            Firmware fw = WfracClient.firmware(raw);
            AirconState st = AirconStatCodec.decode(WfracClient.str(WfracClient.contents(raw), "airconStat"));
            client.accountMode = fw.accountMode(st != null ? st.modelNr : null);
            WfracClient.Registration reg = client.register(id, timezone);
            AccountMode used = reg.mode;
            boolean fallback = reg.fallback;
            Integer code = reg.code;
            if (code == null || code != 0) {
                logger.warn("Enroll {}: updateAccountInfo refused with result {}; adopting without account "
                        + "(account management \"aws\")", id, code);
                used = AccountMode.AWS;
                fallback = true;
            }
            logger.info("Enrolled {}: firmware {}, account management {}{}", id, fw, used.id(),
                    fallback ? " (fallback)" : "");
            Map<String, String> p = new HashMap<>();
            p.put(K_AIRCON_ID, id);
            p.put(K_MAC, mac);
            p.put(K_FIRM_TYPE, fw.firmType);
            p.put(K_WIRELESS, fw.wireless);
            p.put(K_MCU, fw.mcu);
            store.put(p);
            setAccountMode(used, fallback);
        } finally {
            lock.unlock();
        }
    }

    /**
     * Forgets the device on the unit. Only V1 deletes the account: under V2 all clients (the
     * official app included) share the unit's MAC as account, in "aws" mode there is none.
     */
    public void deregister() {
        lock.lock();
        try {
            AccountMode mode = accountMode;
            if (mode == AccountMode.V1 && !airconId.isEmpty()) {
                try {
                    Integer code = WfracClient.resultCode(client.deleteAccount(airconId));
                    logger.info("deleteAccountInfo for {}: result {}", airconId, code);
                } catch (IOException e) {
                    logger.warn("deleteAccountInfo for {} failed: {}", airconId, e.getMessage());
                }
            } else {
                logger.info("Deregister {}: account management {}, no account deleted", airconId,
                        mode == null ? "<undetermined>" : mode.id());
            }
        } finally {
            lock.unlock();
        }
    }

    // ── polling ───────────────────────────────────────────────────────────────

    public PollResult poll() throws IOException {
        lock.lock();
        try {
            boolean offline = consecutiveFailures >= UNREACHABLE_POLLS;
            client.timeoutMs = offline ? Math.min(OFFLINE_TIMEOUT_MS, timeoutMs) : timeoutMs;
            try {
                JsonObject raw = client.getStatus();
                AirconState state = readState(raw);
                AccountMode modeBefore = accountMode;
                Firmware fw = WfracClient.firmware(raw);
                if (state != null) {
                    followFirmware(fw, state);
                }
                if (modeBefore == AccountMode.V1 && accountMode == AccountMode.V1) {
                    learnOperatorId(raw);
                }
                if (state != null) {
                    lastState = state;
                    accumulateEnergy(state);
                }
                consecutiveFailures = 0;
                client.timeoutMs = timeoutMs;
                return new PollResult(raw, state, fw, energyTotalKwh);
            } catch (IOException | RuntimeException e) {
                consecutiveFailures++;
                throw e instanceof IOException io ? io : new IOException(e.getMessage(), e);
            }
        } finally {
            lock.unlock();
        }
    }

    /** V1 only: if our own operatorId is no longer registered, use one the unit knows. */
    private void learnOperatorId(JsonObject raw) {
        List<String> remote = WfracClient.remoteList(raw);
        if (!remote.isEmpty() && !remote.contains(client.operatorId)) {
            String learned = remote.get(0);
            logger.info("{}: own operatorId not registered (V1); using {} from the unit's account list", airconId,
                    learned);
            client.operatorId = learned;
            store.put(Map.of(K_OPERATOR_ID, learned));
        }
    }

    /** Tracks firmware; (re-)registers when the account format it calls for changes. */
    private void followFirmware(Firmware fw, AirconState state) throws IOException {
        Firmware stored = new Firmware(store.get(K_FIRM_TYPE), store.get(K_WIRELESS), store.get(K_MCU));
        if (!fw.equals(stored)) {
            if (!stored.isEmpty()) {
                logger.info("Firmware of {} changed: {} -> {}", airconId, stored, fw);
                if (accountMode == AccountMode.AWS) {
                    // "aws" was a workaround for the old firmware; follow the rule again.
                    logger.info("Account management \"aws\" of {} dropped after firmware change", airconId);
                    accountFallback = false;
                }
            }
            Map<String, String> p = new HashMap<>();
            p.put(K_FIRM_TYPE, fw.firmType);
            p.put(K_WIRELESS, fw.wireless);
            p.put(K_MCU, fw.mcu);
            store.put(p);
        }
        AccountMode current = accountMode;
        AccountMode desired = accountFallback && current != null ? current : fw.accountMode(state.modelNr);
        if (desired != current) {
            logger.info("Account management for {}: {} -> {} (firmware {})", airconId,
                    current == null ? "<undetermined>" : current.id(), desired.id(), fw);
            if (!register(desired, false)) {
                // No retry on every poll; a refused write registers again.
                setAccountMode(desired, accountFallback);
            }
        }
    }

    private void accumulateEnergy(AirconState state) {
        Double value = state.energyRunKwh;
        if (value == null) {
            return;
        }
        Double last = energyRunLastKwh;
        double delta;
        if (last == null) {
            delta = 0.0; // first value seen: start counting from here
        } else if (value >= last) {
            delta = value - last;
        } else {
            delta = value; // new run started from 0
        }
        if (last == null || !last.equals(value) || delta != 0) {
            energyTotalKwh = Math.round((energyTotalKwh + delta) * 100.0) / 100.0;
            energyRunLastKwh = value;
            Map<String, String> p = new HashMap<>();
            p.put(K_ENERGY_TOTAL, Double.toString(energyTotalKwh));
            p.put(K_ENERGY_RUN_LAST, Double.toString(value));
            store.put(p);
        }
    }

    /**
     * Decodes a status answer; fills in byte-12 fields that legacy-bus units cannot report (they report
     * byte 12 as a constant 1, so horizontal vane and 3D auto read back as auto/off).
     */
    private @Nullable AirconState readState(JsonObject raw) {
        AirconState state = AirconStatCodec.decode(WfracClient.str(WfracClient.contents(raw), "airconStat"));
        if (state == null) {
            return null;
        }
        Integer b12 = state.byte12;
        Boolean a3Cmd = auto3dCmd;
        boolean hasCmd = !vaneHorizontalCmd.isEmpty() && a3Cmd != null;
        boolean mismatch = a3Cmd != null && hasCmd
                && (!state.vaneHorizontal.equals(vaneHorizontalCmd) || state.auto3d != a3Cmd.booleanValue());
        boolean legacy = byte12Legacy;
        if (b12 != null && b12 != 0x01) {
            byte12Mismatches = 0;
            legacy = false;
        } else if (b12 != null && b12 == 0x01 && mismatch) {
            byte12Mismatches++;
            if (byte12Mismatches >= 2) {
                legacy = true;
            }
        } else if (!mismatch) {
            byte12Mismatches = 0;
        }
        if (legacy != byte12Legacy) {
            byte12Legacy = legacy;
            logger.info("{}: byte 12 {}; horizontal vane / 3D auto {}", airconId,
                    legacy ? "is constant (legacy bus)" : "is reported",
                    legacy ? "taken from the last command" : "read from the unit");
            store.put(Map.of(K_BYTE12_LEGACY, Boolean.toString(legacy)));
        }
        if (byte12Legacy && a3Cmd != null && hasCmd) {
            state.vaneHorizontal = vaneHorizontalCmd;
            state.auto3d = a3Cmd;
        }
        return state;
    }

    // ── commands ──────────────────────────────────────────────────────────────

    /**
     * Sends changes: refreshes the state (the unit takes a full state block and the IR remote may have
     * changed things), merges, sends; on a refusal recovers the account once and retries; polls again.
     *
     * @return the poll after the command
     */
    public PollResult apply(Changes changes) throws IOException {
        lock.lock();
        try {
            AirconState state = lastState;
            try {
                AirconState fresh = readState(client.getStatus());
                if (fresh != null) {
                    lastState = state = fresh;
                } else {
                    logger.warn("State refresh before command returned no state for {}; using cached state", airconId);
                }
            } catch (IOException e) {
                logger.warn("State refresh before command failed for {}: {}; using cached state", airconId,
                        e.getMessage());
            }
            if (state == null) {
                throw new IOException("no state known for " + airconId + "; command not sent");
            }
            AirconState merged = changes.applyTo(state);
            rememberByte12Command(merged);
            String blob = AirconStatCodec.encode(merged);
            logger.debug("Sending to {}: {} -> {}", airconId, changes, merged);
            Integer code = WfracClient.resultCode(client.setStatus(airconId, blob));
            if (code != null && WfracClient.WRITE_REFUSALS.contains(code) && recoverWrite(code)) {
                code = WfracClient.resultCode(client.setStatus(airconId, blob));
            }
            if (code == null || code != 0) {
                logger.warn("setAirconStat for {} answered result {}", airconId, code);
            }
            JsonObject debug = new JsonObject();
            debug.addProperty("changes", changes.toString());
            debug.addProperty("result", code);
            debug.addProperty("blob", blob);
            lastCommandDebug = debug;
            return poll();
        } finally {
            lock.unlock();
        }
    }

    private void rememberByte12Command(AirconState merged) {
        String lr = AirconState.isOneOf(merged.vaneHorizontal, AirconState.VANES_HORIZONTAL) ? merged.vaneHorizontal
                : "auto";
        boolean a3 = merged.auto3d;
        byte12Mismatches = 0;
        Boolean a3Cmd = auto3dCmd;
        if (!lr.equals(vaneHorizontalCmd) || a3Cmd == null || a3Cmd != a3) {
            vaneHorizontalCmd = lr;
            auto3dCmd = a3;
            Map<String, String> p = new HashMap<>();
            p.put(K_VANE_H_CMD, lr);
            p.put(K_AUTO_3D_CMD, a3 ? "on" : "off");
            store.put(p);
        }
    }

    // ── account management ────────────────────────────────────────────────────

    private void setAccountMode(AccountMode mode, boolean fallback) {
        accountMode = mode;
        accountFallback = fallback;
        client.accountMode = mode;
        client.mac = mac;
        Map<String, String> p = new HashMap<>();
        p.put(K_ACCOUNT_MODE, mode.id());
        p.put(K_ACCOUNT_FALLBACK, Boolean.toString(fallback));
        p.put(K_MAC, mac);
        store.put(p);
    }

    private void ensureMac() {
        if (mac.isEmpty()) {
            try {
                mac = WfracClient.mac(client.getDeviceInfo());
            } catch (IOException e) {
                logger.warn("getDeviceInfo for MAC failed on {}: {}", airconId, e.getMessage());
            }
            if (mac.isEmpty()) {
                mac = airconId;
            }
        }
        client.mac = mac;
    }

    /** Registers in {@code mode} (with one try in the other format); true on result 0. */
    private boolean register(AccountMode mode, boolean forceFallback) throws IOException {
        ensureMac();
        client.accountMode = mode;
        WfracClient.Registration reg = client.register(airconId, timezone);
        Integer code = reg.code;
        if (code == null || code != 0) {
            logger.warn("Registration of {} as {} failed with result {}", airconId, mode.id(), code);
            AccountMode current = accountMode;
            client.accountMode = current != null ? current : AccountMode.V1;
            return false;
        }
        setAccountMode(reg.mode, reg.fallback || forceFallback);
        logger.info("Registered {} with account management {}{}", airconId, reg.mode.id(),
                reg.fallback || forceFallback ? " (fallback; firmware rule overridden)" : "");
        return true;
    }

    /**
     * setAirconStat was refused (2/20): switch V1 -> V2 once, or register again. When the unit takes no
     * registration at all, fall back to operatorId "aws". True when the write should be retried.
     */
    private boolean recoverWrite(int code) throws IOException {
        if (accountMode == AccountMode.AWS) {
            // E.g. after a firmware update to V2 (033/222 answers "aws" with 20).
            logger.warn("setAirconStat refused on {} with result {} (account management \"aws\"); switching to V2",
                    airconId, code);
            if (!register(AccountMode.V2, true)) {
                ensureMac();
                setAccountMode(AccountMode.V2, true);
            }
            return true;
        }
        boolean ok;
        if (client.accountMode != AccountMode.V2) {
            logger.warn("setAirconStat refused on {} with result {} in V1 format; switching to V2", airconId, code);
            ok = register(AccountMode.V2, true);
        } else {
            logger.warn("setAirconStat refused on {} with result {}; registering again", airconId, code);
            ok = register(AccountMode.V2, accountFallback);
        }
        if (ok) {
            return true;
        }
        logger.warn("Registration refused on {}; sending writes with operatorId \"aws\"", airconId);
        setAccountMode(AccountMode.AWS, true);
        return true;
    }

    // ── helpers ───────────────────────────────────────────────────────────────

    private static String nz(@Nullable String s) {
        return s == null ? "" : s;
    }

    private static double parseDouble(@Nullable String s, double dflt) {
        try {
            return s == null ? dflt : Double.parseDouble(s);
        } catch (NumberFormatException e) {
            return dflt;
        }
    }
}
