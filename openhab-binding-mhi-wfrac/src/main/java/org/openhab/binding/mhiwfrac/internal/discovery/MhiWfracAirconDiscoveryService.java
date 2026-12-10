/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.net.Inet4Address;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.jmdns.ServiceEvent;
import javax.jmdns.ServiceInfo;
import javax.jmdns.ServiceListener;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracBridgeHandler;
import org.openhab.binding.mhiwfrac.internal.protocol.WfracDevice;
import org.openhab.core.config.discovery.AbstractThingHandlerDiscoveryService;
import org.openhab.core.config.discovery.DiscoveryResultBuilder;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.ThingUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Finds the WF-RAC modules for one bridge, in one of two ways (bridge setting {@code useMdns}):
 * <ul>
 * <li><b>mDNS</b> (default): listens for the modules' announcements ({@code _beaver._tcp.local.}) through
 * openHAB's shared mDNS client. A manual scan sends one mDNS query. No network scan runs.</li>
 * <li><b>Network scan</b>: probes the bridge's subnets on the WF-RAC port. A scan starts shortly after the
 * bridge goes ONLINE and after each change of its settings ({@link #applySettings()}); the background scan
 * is checked every minute and runs when the bridge's {@code backgroundScan} interval (minutes, 0 = off) has
 * passed since the last one.</li>
 * </ul>
 * Either way, a module counts as found only once it has answered getDeviceInfo with its airconId, so both
 * paths report the same results. Created by openHAB for each bridge handler
 * ({@link MhiWfracBridgeHandler#getServices()}).
 */
@NonNullByDefault
public class MhiWfracAirconDiscoveryService extends AbstractThingHandlerDiscoveryService<MhiWfracBridgeHandler> {
    private static final int SCAN_TIMEOUT_S = 120;
    private static final int SCAN_SOON_DELAY_S = 10;
    /** After a query, answers are probed for this long even if the module was probed a moment ago. */
    private static final long MDNS_FORCE_MS = TimeUnit.SECONDS.toMillis(30);
    /** How long jmDNS keeps trying to resolve an announced service (in the background). */
    private static final int MDNS_RESOLVE_TIMEOUT_MS = 3000;
    /** A module announced again within this time is not asked for its device info again. */
    private static final long MDNS_REPROBE_MS = TimeUnit.MINUTES.toMillis(1);

    private final Logger logger = LoggerFactory.getLogger(MhiWfracAirconDiscoveryService.class);
    private final NetworkScanner scanner = new NetworkScanner();
    private final AtomicBoolean running = new AtomicBoolean();
    /** host:port → time of the last getDeviceInfo probe after an mDNS announcement */
    private final Map<String, Long> mdnsProbed = new ConcurrentHashMap<>();
    private final ServiceListener mdnsListener = new MdnsListener();
    private volatile @Nullable ScheduledFuture<?> backgroundJob;
    private volatile @Nullable ScheduledFuture<?> soonJob;
    private volatile long lastScan;
    /** mDNS client the listener is registered with, null when not listening. */
    private @Nullable MDNSClient mdnsListening;
    /** Runs the probes after mDNS announcements; null when not listening. */
    private volatile @Nullable ExecutorService mdnsExecutor;
    /** Until this time (ms), announcements are probed even if probed a moment ago (set by a query). */
    private volatile long forceUntil;
    /**
     * Set by {@link #dispose()}. A scan queued before (manual scan, {@link #scanSoon()}) may still run
     * afterwards; it must not register the mDNS listener again or report results.
     */
    private volatile boolean disposed;

    public MhiWfracAirconDiscoveryService() {
        super(MhiWfracBridgeHandler.class, Set.of(THING_TYPE_AIRCON), SCAN_TIMEOUT_S, true);
    }

    @Override
    public void initialize() {
        super.initialize();
        thingHandler.setDiscoveryService(this);
        applySettings();
    }

    /**
     * Bridge (re)initialised: starts or stops listening for mDNS announcements to match {@code useMdns}
     * and looks for units in a few seconds.
     */
    public void applySettings() {
        scanner.cancel(); // a network scan still running with the old settings; it ends within seconds
        if (thingHandler.getBridgeConfig().useMdns) {
            startMdns();
        } else {
            stopMdns();
        }
        // a job still busy with the old settings (e.g. the scan just cancelled) must not swallow this one
        ScheduledFuture<?> job = soonJob;
        if (job != null) {
            job.cancel(false);
        }
        scanSoon();
    }

    /** Looks for units in a few seconds (bridge ONLINE, settings changed); repeated calls are combined. */
    public void scanSoon() {
        if (disposed) {
            return;
        }
        ScheduledFuture<?> job = soonJob;
        if (job == null || job.isDone()) {
            soonJob = scheduler.schedule(this::scanLogged, SCAN_SOON_DELAY_S, TimeUnit.SECONDS);
        }
    }

    @Override
    protected void startScan() {
        scheduler.execute(this::scanLogged);
    }

    @Override
    protected synchronized void stopScan() {
        scanner.cancel();
        super.stopScan();
    }

    @Override
    protected void startBackgroundDiscovery() {
        ScheduledFuture<?> job = backgroundJob;
        if (job == null || job.isDone()) {
            backgroundJob = scheduler.scheduleWithFixedDelay(() -> {
                try {
                    backgroundTick();
                } catch (RuntimeException e) {
                    logger.warn("background discovery failed: {}", e.toString(), e);
                }
            }, 1, 1, TimeUnit.MINUTES);
        }
    }

    @Override
    protected void stopBackgroundDiscovery() {
        ScheduledFuture<?> job = backgroundJob;
        if (job != null) {
            job.cancel(true);
            backgroundJob = null;
        }
    }

    @Override
    public void dispose() {
        disposed = true;
        thingHandler.setDiscoveryService(null);
        ScheduledFuture<?> job = soonJob;
        if (job != null) {
            job.cancel(true);
        }
        stopBackgroundDiscovery();
        stopMdns();
        scanner.cancel();
        super.dispose();
    }

    private void backgroundTick() {
        MhiWfracBridgeConfiguration cfg = thingHandler.getBridgeConfig();
        // with mDNS the modules announce themselves: no periodic network scan
        if (!cfg.useMdns && cfg.backgroundScan > 0
                && System.currentTimeMillis() - lastScan >= TimeUnit.MINUTES.toMillis(cfg.backgroundScan)) {
            scan();
        }
    }

    /** {@link #scan()} for the scheduler, which would drop an exception without a trace. */
    private void scanLogged() {
        try {
            scan();
        } catch (RuntimeException e) {
            logger.warn("discovery failed: {}", e.toString(), e);
        }
    }

    void scan() {
        if (disposed) {
            return;
        }
        if (thingHandler.getBridgeConfig().useMdns) {
            mdnsQuery();
        } else {
            networkScan();
        }
    }

    // ── mDNS ─────────────────────────────────────────────────────────────────
    // jmDNS calls the listener on its own threads; everything that waits (the getDeviceInfo probe) runs on
    // this service's own mDNS thread, never on jmDNS's threads or openHAB's shared discovery pool, and no
    // blocking jmDNS call (list, getServiceInfo) is used: with one jmDNS instance per network interface
    // those can take very long, and while they wait they hold the threads other work needs.

    private synchronized void startMdns() {
        if (!disposed && mdnsListening == null) {
            MDNSClient client = thingHandler.getMdnsClient();
            ExecutorService executor = mdnsExecutor;
            if (executor == null || executor.isShutdown()) {
                mdnsExecutor = Executors.newSingleThreadExecutor(r -> {
                    Thread t = new Thread(r, "OH-binding-mhi-wfrac-mdns-" + thingHandler.getThing().getUID().getId());
                    t.setDaemon(true);
                    return t;
                });
            }
            client.addServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
            mdnsListening = client;
            logger.debug("listening for mDNS announcements {}", MDNS_SERVICE_TYPE);
        }
    }

    private synchronized void stopMdns() {
        MDNSClient client = mdnsListening;
        if (client != null) {
            client.removeServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
            mdnsListening = null;
            mdnsProbed.clear();
            logger.debug("stopped listening for mDNS announcements");
        }
        ExecutorService executor = mdnsExecutor;
        if (executor != null) {
            executor.shutdownNow();
            mdnsExecutor = null;
        }
    }

    /**
     * Asks the network for all WF-RAC modules: registers the listener again, which makes jmDNS report the
     * modules it already knows and send a new query. Answers in the next {@link #MDNS_FORCE_MS} are probed
     * even if the module was probed a moment ago. Returns at once.
     */
    private synchronized void mdnsQuery() {
        lastScan = System.currentTimeMillis();
        forceUntil = lastScan + MDNS_FORCE_MS;
        MDNSClient client = mdnsListening;
        if (client == null) {
            startMdns();
        } else {
            client.removeServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
            client.addServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
        }
        logger.debug("mDNS query sent for {}", MDNS_SERVICE_TYPE);
    }

    /** Runs a task on the mDNS thread; errors are logged instead of lost. */
    private void onMdnsThread(String what, Runnable task) {
        ExecutorService executor = mdnsExecutor;
        if (executor == null || executor.isShutdown()) {
            return; // mDNS switched off or service disposed meanwhile
        }
        try {
            executor.execute(() -> {
                try {
                    task.run();
                } catch (RuntimeException e) {
                    logger.warn("{} failed: {}", what, e.toString(), e);
                }
            });
        } catch (RejectedExecutionException e) {
            // shut down between the check and execute: nothing to do
        }
    }

    /**
     * A module announced itself (or answered a query): ask it for its device info, which also proves it
     * is a WF-RAC module. Announcements repeated within {@link #MDNS_REPROBE_MS} are skipped unless
     * {@code force} is set or a query was just sent.
     */
    private void announced(ServiceInfo info, boolean force) {
        String host = ipv4(info);
        if (host == null) {
            logger.debug("mDNS announcement {} without IPv4 address, ignored", info.getQualifiedName());
            return;
        }
        // the port is fixed in the firmware; some announcements carry none
        int port = info.getPort() > 0 ? info.getPort() : DEFAULT_PORT;
        long now = System.currentTimeMillis();
        Long last = mdnsProbed.put(host + ":" + port, now);
        if (!force && now >= forceUntil && last != null && now - last < MDNS_REPROBE_MS) {
            return;
        }
        logger.debug("mDNS announcement {} at {}:{}", info.getServer(), host, port);
        MhiWfracBridgeConfiguration cfg = thingHandler.getBridgeConfig();
        NetworkScanner.Found found = scanner.probe(host, port, Math.max(100, cfg.connectTimeout),
                Math.max(2, cfg.timeout) * 1000);
        if (found != null) {
            found(found);
        } else {
            logger.debug("{}:{} announced itself but did not answer getDeviceInfo", host, port);
        }
    }

    /** First IPv4 address of an mDNS announcement (the modules have no IPv6), or null. */
    static @Nullable String ipv4(ServiceInfo info) {
        Inet4Address[] addresses = info.getInet4Addresses();
        return addresses.length > 0 ? addresses[0].getHostAddress() : null;
    }

    @NonNullByDefault({}) // implements an interface without null annotations
    private class MdnsListener implements ServiceListener {
        @Override
        public void serviceAdded(ServiceEvent event) {
            // the event carries no address yet: ask jmDNS to resolve it; the answer comes as serviceResolved
            ServiceInfo info = event.getInfo();
            if (info != null && info.hasData() && ipv4(info) != null) {
                onMdnsThread("mDNS announcement", () -> announced(info, false));
            } else {
                event.getDNS().requestServiceInfo(event.getType(), event.getName(), MDNS_RESOLVE_TIMEOUT_MS);
            }
        }

        @Override
        public void serviceRemoved(ServiceEvent event) {
            // a module going quiet says nothing; its thing goes OFFLINE through polling
        }

        @Override
        public void serviceResolved(ServiceEvent event) {
            ServiceInfo info = event.getInfo();
            onMdnsThread("mDNS announcement", () -> announced(info, false));
        }
    }

    // ── network scan ─────────────────────────────────────────────────────────

    private void networkScan() {
        if (!running.compareAndSet(false, true)) {
            logger.debug("Scan already running");
            return;
        }
        try {
            lastScan = System.currentTimeMillis();
            MhiWfracBridgeConfiguration cfg = thingHandler.getBridgeConfig();
            List<String> hosts;
            try {
                hosts = NetworkScanner.hostsFor(cfg.scanSubnets);
            } catch (IllegalArgumentException e) {
                logger.warn("scan not started, scanSubnets invalid: {}", e.getMessage());
                return;
            }
            logger.debug("scanning {} host(s) on port {}", hosts.size(), cfg.scanPort);
            scanner.scan(hosts, cfg.scanPort, Math.max(100, cfg.connectTimeout), Math.max(2, cfg.timeout) * 1000,
                    this::found);
            logger.debug("scan finished");
        } finally {
            running.set(false);
        }
    }

    // ── results ──────────────────────────────────────────────────────────────

    private void found(NetworkScanner.Found found) {
        if (disposed) {
            return; // a probe that finished after dispose()
        }
        MhiWfracBridgeHandler bridge = thingHandler;
        bridge.unitFound(found);
        ThingUID bridgeUID = bridge.getThing().getUID();
        ThingUID uid = new ThingUID(THING_TYPE_AIRCON, bridgeUID,
                found.airconId.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9_-]", ""));
        thingDiscovered(DiscoveryResultBuilder.create(uid).withThingType(THING_TYPE_AIRCON).withBridge(bridgeUID)
                .withProperties(Map.of(CONFIG_HOST, found.host, CONFIG_PORT, found.port, PROPERTY_AIRCON_ID,
                        found.airconId, WfracDevice.K_MAC, found.mac))
                .withRepresentationProperty(PROPERTY_AIRCON_ID).withLabel("WF-RAC " + found.host).build());
    }
}
