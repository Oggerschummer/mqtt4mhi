/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.io.IOException;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.measure.quantity.Temperature;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.MhiWfracConfiguration;
import org.openhab.binding.mhiwfrac.internal.protocol.AccountMode;
import org.openhab.binding.mhiwfrac.internal.protocol.AirconStatCodec;
import org.openhab.binding.mhiwfrac.internal.protocol.AirconState;
import org.openhab.binding.mhiwfrac.internal.protocol.Changes;
import org.openhab.binding.mhiwfrac.internal.protocol.HttpWfracTransport;
import org.openhab.binding.mhiwfrac.internal.protocol.WfracClient;
import org.openhab.binding.mhiwfrac.internal.protocol.WfracDevice;
import org.openhab.core.config.core.Configuration;
import org.openhab.core.i18n.TimeZoneProvider;
import org.openhab.core.library.types.DecimalType;
import org.openhab.core.library.types.OnOffType;
import org.openhab.core.library.types.QuantityType;
import org.openhab.core.library.types.StringType;
import org.openhab.core.library.unit.SIUnits;
import org.openhab.core.library.unit.Units;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.ChannelUID;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingStatus;
import org.openhab.core.thing.ThingStatusDetail;
import org.openhab.core.thing.ThingStatusInfo;
import org.openhab.core.thing.binding.BaseThingHandler;
import org.openhab.core.types.Command;
import org.openhab.core.types.RefreshType;
import org.openhab.core.types.State;
import org.openhab.core.types.UnDefType;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;

/**
 * Handler of one WF-RAC indoor unit.
 *
 * Commands arriving within {@value #COMMAND_DEBOUNCE_MS} ms are combined into one setAirconStat
 * (the unit always takes a full state block).
 */
@NonNullByDefault
public class MhiWfracHandler extends BaseThingHandler {
    private static final long COMMAND_DEBOUNCE_MS = 300;

    private final Logger logger = LoggerFactory.getLogger(MhiWfracHandler.class);
    private final TimeZoneProvider timeZoneProvider;
    private final Gson gson = new GsonBuilder().disableHtmlEscaping().create();
    private final Object pendingLock = new Object();
    /** A REFRESH poll is queued (REFRESH commands for all linked channels arrive at once). */
    private final AtomicBoolean refreshQueued = new AtomicBoolean();

    private volatile @Nullable WfracDevice device;
    private volatile @Nullable ScheduledFuture<?> pollJob;
    /**
     * Set by {@link #dispose()}: a {@link #restart()} that arrives late (from the bridge or an IP change)
     * must not start polling again.
     */
    private volatile boolean disposed;
    private @Nullable ScheduledFuture<?> commandJob;
    private @Nullable Changes pending;

    public MhiWfracHandler(Thing thing, TimeZoneProvider timeZoneProvider) {
        super(thing);
        this.timeZoneProvider = timeZoneProvider;
    }

    @Override
    public void initialize() {
        disposed = false;
        updateStatus(ThingStatus.UNKNOWN);
        // restart, not start: once UNKNOWN is set, the bridge may already have started polling
        // (bridgeStatusChanged); a plain start would leave that job running beside the new one
        restart();
    }

    @Override
    public void dispose() {
        disposed = true;
        stop();
    }

    @Override
    public void bridgeStatusChanged(ThingStatusInfo bridgeStatusInfo) {
        if (bridgeStatusInfo.getStatus() == ThingStatus.ONLINE) {
            restart();
        } else {
            stop();
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.BRIDGE_OFFLINE);
        }
    }

    /** Re-reads configuration and bridge settings and starts again. */
    synchronized void restart() {
        stop();
        start();
    }

    /**
     * Called by the bridge when the scan finds this unit at another address.
     *
     * @return true if the address changed
     */
    synchronized boolean followAddress(String host, int port) {
        MhiWfracConfiguration cfg = getConfigAs(MhiWfracConfiguration.class);
        if (host.equals(cfg.host.trim()) && port == cfg.port) {
            return false;
        }
        Configuration c = editConfiguration();
        c.put(CONFIG_HOST, host);
        c.put(CONFIG_PORT, BigDecimal.valueOf(port));
        updateConfiguration(c);
        restart();
        return true;
    }

    private synchronized void start() {
        if (disposed) {
            return;
        }
        MhiWfracConfiguration cfg = getConfigAs(MhiWfracConfiguration.class);
        if (cfg.host.isBlank()) {
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.CONFIGURATION_ERROR,
                    "@text/offline.conf-error-host-missing");
            return;
        }
        Bridge bridge = getBridge();
        if (bridge == null) {
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.CONFIGURATION_ERROR,
                    "@text/offline.conf-error-no-bridge");
            return;
        }
        if (!(bridge.getHandler() instanceof MhiWfracBridgeHandler bridgeHandler)
                || bridge.getStatus() != ThingStatus.ONLINE) {
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.BRIDGE_OFFLINE);
            return;
        }
        MhiWfracBridgeConfiguration defaults = bridgeHandler.getBridgeConfig();
        Integer ownRefresh = cfg.refreshInterval;
        Integer ownTimeout = cfg.timeout;
        int refresh = Math.max(10, ownRefresh != null ? ownRefresh : defaults.refreshInterval);
        int timeoutMs = Math.max(2, ownTimeout != null ? ownTimeout : defaults.timeout) * 1000;
        String operatorId = cfg.operatorId.trim();
        if (!operatorId.isEmpty()) {
            updateProperty(WfracDevice.K_OPERATOR_ID, operatorId); // configured ID wins
        } else {
            operatorId = thing.getProperties().getOrDefault(WfracDevice.K_OPERATOR_ID, "");
        }
        if (operatorId.isEmpty()) {
            // Derived from the thing UID: stable across restarts even where properties are not persisted.
            operatorId = UUID.nameUUIDFromBytes(("mhi-wfrac:" + thing.getUID()).getBytes(StandardCharsets.UTF_8))
                    .toString();
        }
        String airconId = thing.getProperties().getOrDefault(WfracDevice.K_AIRCON_ID, "");
        device = new WfracDevice(new HttpWfracTransport(cfg.host.trim(), cfg.port), new PropertyStore(), airconId,
                operatorId, timeoutMs, timeZoneProvider.getTimeZone().getId());
        pollJob = scheduler.scheduleWithFixedDelay(this::pollCycle, 0, refresh, TimeUnit.SECONDS);
    }

    private synchronized void stop() {
        ScheduledFuture<?> job = pollJob;
        if (job != null) {
            job.cancel(true);
            pollJob = null;
        }
        synchronized (pendingLock) {
            ScheduledFuture<?> cmd = commandJob;
            if (cmd != null) {
                cmd.cancel(false);
                commandJob = null;
            }
            pending = null;
        }
        device = null;
    }

    @Override
    public void handleRemoval() {
        WfracDevice d = device;
        scheduler.execute(() -> {
            if (d != null && d.isEnrolled()) {
                d.deregister();
            }
            updateStatus(ThingStatus.REMOVED);
        });
    }

    // ── polling ───────────────────────────────────────────────────────────────

    private void pollCycle() {
        WfracDevice d = device;
        if (d == null) {
            return;
        }
        try {
            if (!d.isEnrolled()) {
                d.enroll();
            }
            publish(d, d.poll());
        } catch (IOException | RuntimeException e) {
            handleFailure(d, e);
        }
    }

    private void handleFailure(WfracDevice d, Exception e) {
        if (device != d) { // NOPMD: identity, is d still this handler's device?
            return; // handler disposed or re-initialised meanwhile
        }
        if (!d.isEnrolled()) {
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.COMMUNICATION_ERROR,
                    statusText("offline.comm-error-enrolment-failed", e.getMessage()));
        } else if (d.consecutiveFailures() >= WfracDevice.UNREACHABLE_POLLS) {
            updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.COMMUNICATION_ERROR, e.getMessage());
        }
        logger.debug("{}: poll failed ({} in a row): {}", thing.getUID(), d.consecutiveFailures(), e.toString());
    }

    private void publish(WfracDevice d, WfracDevice.PollResult r) {
        if (device != d) { // NOPMD: identity, is d still this handler's device?
            return; // handler disposed or re-initialised meanwhile
        }
        AirconState s = r.state;
        if (s != null) {
            updateState(CH_POWER, OnOffType.from(s.power));
            updateState(CH_HVAC_MODE, new StringType(s.hvacMode()));
            updateState(CH_MODE, new StringType(s.mode));
            updateState(CH_TARGET_TEMPERATURE, new QuantityType<>(s.targetTemperature, SIUnits.CELSIUS));
            updateState(CH_FAN, new StringType(s.fan));
            updateState(CH_VANE_VERTICAL, new StringType(s.vaneVertical));
            updateState(CH_VANE_HORIZONTAL, new StringType(s.vaneHorizontal));
            updateState(CH_AUTO_3D, OnOffType.from(s.auto3d));
            updateState(CH_INDOOR_TEMPERATURE, temperature(s.indoorTemperature));
            updateState(CH_OUTDOOR_TEMPERATURE, temperature(s.outdoorTemperature));
            Double run = s.energyRunKwh;
            updateState(CH_ENERGY_RUN, run == null ? UnDefType.UNDEF : new QuantityType<>(run, Units.KILOWATT_HOUR));
            updateState(CH_ENERGY_TOTAL, new QuantityType<>(r.energyTotalKwh, Units.KILOWATT_HOUR));
            updateState(CH_ERROR_CODE, new StringType(s.errorCode));
        }
        if (isLinked(CH_RAW)) {
            updateState(CH_RAW, new StringType(rawJson(d, r)));
        }
        Map<String, String> p = new HashMap<>();
        p.put(Thing.PROPERTY_VENDOR, "Mitsubishi Heavy Industries");
        p.put(Thing.PROPERTY_FIRMWARE_VERSION, r.firmware.toString());
        if (s != null) {
            p.put(Thing.PROPERTY_MODEL_ID, Integer.toString(s.modelNr));
        }
        updateProperties(p);
        updateStatus(ThingStatus.ONLINE);
    }

    private String rawJson(WfracDevice d, WfracDevice.PollResult r) {
        JsonObject o = new JsonObject();
        o.add("response", r.raw);
        String blob = WfracClient.str(WfracClient.contents(r.raw), "airconStat");
        if (!blob.isEmpty()) {
            o.add("blob", gson.toJsonTree(AirconStatCodec.debugBlob(blob)));
        }
        AccountMode mode = d.accountMode();
        o.addProperty("account_mode", mode == null ? "" : mode.id());
        o.addProperty("account_fallback", d.accountFallback());
        o.addProperty("byte12_legacy", d.byte12Legacy());
        JsonObject lastCommand = d.lastCommandDebug();
        if (lastCommand != null) {
            o.add("last_command", lastCommand);
        }
        return gson.toJson(o);
    }

    /**
     * Translatable status description with one argument. openHAB splits the arguments at commas and strips
     * quotes, so neither may appear inside the argument.
     */
    static String statusText(String key, @Nullable String arg) {
        String a = arg == null ? "" : arg.replace(',', ';').replace('"', '\'');
        return "@text/" + key + " [\"" + a + "\"]";
    }

    private static State temperature(@Nullable Double v) {
        return v == null ? UnDefType.UNDEF : new QuantityType<>(v, SIUnits.CELSIUS);
    }

    // ── commands ──────────────────────────────────────────────────────────────

    @Override
    public void handleCommand(ChannelUID channelUID, Command command) {
        if (command instanceof RefreshType) {
            if (refreshQueued.compareAndSet(false, true)) {
                scheduler.execute(() -> {
                    refreshQueued.set(false);
                    pollCycle();
                });
            }
            return;
        }
        Changes c = new Changes();
        try {
            toChanges(channelUID.getId(), command, c);
        } catch (IllegalArgumentException e) {
            logger.warn("{}: command {} on {} rejected: {}", thing.getUID(), command, channelUID.getId(),
                    e.getMessage());
            return;
        }
        if (c.isEmpty()) {
            return;
        }
        synchronized (pendingLock) {
            Changes p = pending;
            if (p == null) {
                pending = c;
            } else {
                p.merge(c);
            }
            ScheduledFuture<?> cmd = commandJob;
            if (cmd == null || cmd.isDone()) {
                commandJob = scheduler.schedule(this::flushCommands, COMMAND_DEBOUNCE_MS, TimeUnit.MILLISECONDS);
            }
        }
    }

    private void flushCommands() {
        Changes c;
        synchronized (pendingLock) {
            c = pending;
            pending = null;
        }
        WfracDevice d = device;
        if (c == null) {
            return;
        }
        if (d == null) {
            logger.warn("{}: not running (offline or starting), command {} dropped", thing.getUID(), c);
            return;
        }
        if (!d.isEnrolled()) {
            logger.warn("{}: not enrolled yet, command {} dropped", thing.getUID(), c);
            return;
        }
        try {
            publish(d, d.apply(c));
        } catch (IOException | RuntimeException e) {
            logger.warn("{}: command {} failed: {}", thing.getUID(), c, e.getMessage());
            handleFailure(d, e);
        }
    }

    static void toChanges(String channel, Command command, Changes c) {
        switch (channel) {
            case CH_POWER -> c.power = onOff(command);
            case CH_AUTO_3D -> c.auto3d = onOff(command);
            case CH_HVAC_MODE -> c.hvacMode(command.toString());
            case CH_MODE -> c.mode = option(command, AirconState.MODES);
            case CH_FAN -> c.fan = option(command, AirconState.FANS);
            case CH_VANE_VERTICAL -> c.vaneVertical = option(command, AirconState.VANES_VERTICAL);
            case CH_VANE_HORIZONTAL -> c.vaneHorizontal = option(command, AirconState.VANES_HORIZONTAL);
            case CH_TARGET_TEMPERATURE -> c.targetTemperature = celsius(command);
            default -> throw new IllegalArgumentException("channel is read-only");
        }
    }

    private static Boolean onOff(Command command) {
        if (command instanceof OnOffType o) {
            return o == OnOffType.ON;
        }
        String v = command.toString().trim().toLowerCase(Locale.ROOT);
        return switch (v) {
            case "on", "true", "1" -> Boolean.TRUE;
            case "off", "false", "0" -> Boolean.FALSE;
            default -> throw new IllegalArgumentException("expected ON/OFF");
        };
    }

    private static String option(Command command, String[] options) {
        String v = command.toString().trim().toLowerCase(Locale.ROOT);
        if (!AirconState.isOneOf(v, options)) {
            throw new IllegalArgumentException("expected one of " + String.join(", ", options));
        }
        return v;
    }

    @SuppressWarnings("unchecked")
    private static Double celsius(Command command) {
        double value;
        if (command instanceof QuantityType<?> q) {
            QuantityType<Temperature> c = ((QuantityType<Temperature>) q).toUnit(SIUnits.CELSIUS);
            if (c == null) {
                throw new IllegalArgumentException("not a temperature: " + command);
            }
            value = c.doubleValue();
        } else if (command instanceof DecimalType d) {
            value = d.doubleValue();
        } else {
            try {
                value = Double.parseDouble(command.toString().trim());
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("not a number: " + command);
            }
        }
        double t = AirconStatCodec.setpoint(value);
        if (t != Math.rint(value * 2) / 2) {
            LoggerFactory.getLogger(MhiWfracHandler.class).warn("Setpoint {} out of range, using {}", value, t);
        }
        return t;
    }

    // ── persistence via thing properties ─────────────────────────────────────

    private final class PropertyStore implements WfracDevice.Store {
        @Override
        public @Nullable String get(String key) {
            return thing.getProperties().get(key);
        }

        @Override
        public void put(Map<String, String> values) {
            updateProperties(values);
        }
    }
}
