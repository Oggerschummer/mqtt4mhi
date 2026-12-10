/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.net.Inet4Address;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.jmdns.ServiceEvent;
import javax.jmdns.ServiceInfo;
import javax.jmdns.ServiceListener;

import org.eclipse.jdt.annotation.NonNull;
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
public class MhiWfracAirconDiscoveryService
        extends AbstractThingHandlerDiscoveryService<@NonNull MhiWfracBridgeHandler> {
    private static final int SCAN_TIMEOUT_S = 120;
    private static final int SCAN_SOON_DELAY_S = 10;
    /** How long an mDNS query waits for answers. */
    private static final Duration MDNS_QUERY_TIMEOUT = Duration.ofSeconds(5);
    /** How long jmDNS may take to resolve an announced service. */
    private static final int MDNS_RESOLVE_TIMEOUT_MS = 3000;
    /** A module announced again within this time is not asked for its device info again. */
    private static final long MDNS_REPROBE_MS = TimeUnit.MINUTES.toMillis(1);

    private final Logger logger = LoggerFactory.getLogger(MhiWfracAirconDiscoveryService.class);
    private final NetworkScanner scanner = new NetworkScanner();
    private final AtomicBoolean running = new AtomicBoolean();
    /** host:port → time of the last getDeviceInfo probe after an mDNS announcement */
    private final Map<String, Long> mdnsProbed = new ConcurrentHashMap<>();
    private final ServiceListener mdnsListener = new MdnsListener();
    private volatile ScheduledFuture<?> backgroundJob;
    private volatile ScheduledFuture<?> soonJob;
    private volatile long lastScan;
    /** mDNS client the listener is registered with, null when not listening. */
    private MDNSClient mdnsListening;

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
        if (thingHandler.getBridgeConfig().useMdns) {
            scanner.cancel(); // a network scan still running from before the switch
            startMdns();
        } else {
            stopMdns();
        }
        scanSoon();
    }

    /** Looks for units in a few seconds (bridge ONLINE, settings changed); repeated calls are combined. */
    public void scanSoon() {
        ScheduledFuture<?> job = soonJob;
        if (job == null || job.isDone()) {
            soonJob = scheduler.schedule(this::scan, SCAN_SOON_DELAY_S, TimeUnit.SECONDS);
        }
    }

    @Override
    protected void startScan() {
        scheduler.execute(this::scan);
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
            backgroundJob = scheduler.scheduleWithFixedDelay(this::backgroundTick, 1, 1, TimeUnit.MINUTES);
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

    private void scan() {
        if (thingHandler.getBridgeConfig().useMdns) {
            mdnsQuery();
        } else {
            networkScan();
        }
    }

    // ── mDNS ─────────────────────────────────────────────────────────────────

    private synchronized void startMdns() {
        if (mdnsListening == null) {
            MDNSClient client = thingHandler.getMdnsClient();
            client.addServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
            mdnsListening = client;
            logger.debug("mhi-wfrac: listening for mDNS announcements {}", MDNS_SERVICE_TYPE);
        }
    }

    private synchronized void stopMdns() {
        MDNSClient client = mdnsListening;
        if (client != null) {
            client.removeServiceListener(MDNS_SERVICE_TYPE, mdnsListener);
            mdnsListening = null;
            mdnsProbed.clear();
            logger.debug("mhi-wfrac: stopped listening for mDNS announcements");
        }
    }

    /** Asks the network once for all WF-RAC modules (one mDNS query) and checks every answer. */
    private void mdnsQuery() {
        if (!running.compareAndSet(false, true)) {
            logger.debug("Discovery already running");
            return;
        }
        try {
            lastScan = System.currentTimeMillis();
            ServiceInfo[] infos = thingHandler.getMdnsClient().list(MDNS_SERVICE_TYPE, MDNS_QUERY_TIMEOUT);
            logger.debug("mhi-wfrac: mDNS query found {} announcement(s)", infos.length);
            for (ServiceInfo info : infos) {
                announced(info, true);
            }
        } finally {
            running.set(false);
        }
    }

    /**
     * A module announced itself (or answered a query): ask it for its device info, which also proves it
     * is a WF-RAC module. Announcements repeated within {@link #MDNS_REPROBE_MS} are skipped unless
     * {@code force} is set (query, manual scan).
     */
    private void announced(ServiceInfo info, boolean force) {
        String host = ipv4(info);
        if (host == null) {
            logger.debug("mhi-wfrac: mDNS announcement {} without IPv4 address, ignored", info.getQualifiedName());
            return;
        }
        // the port is fixed in the firmware; some announcements carry none
        int port = info.getPort() > 0 ? info.getPort() : DEFAULT_PORT;
        long now = System.currentTimeMillis();
        Long last = mdnsProbed.put(host + ":" + port, now);
        if (!force && last != null && now - last < MDNS_REPROBE_MS) {
            return;
        }
        logger.debug("mhi-wfrac: mDNS announcement {} at {}:{}", info.getServer(), host, port);
        MhiWfracBridgeConfiguration cfg = thingHandler.getBridgeConfig();
        NetworkScanner.Found found = scanner.probe(host, port, Math.max(100, cfg.connectTimeout),
                Math.max(2, cfg.timeout) * 1000);
        if (found != null) {
            found(found);
        } else {
            logger.debug("mhi-wfrac: {}:{} announced itself but did not answer getDeviceInfo", host, port);
        }
    }

    /** First IPv4 address of an mDNS announcement (the modules have no IPv6), or null. */
    static String ipv4(ServiceInfo info) {
        Inet4Address[] addresses = info.getInet4Addresses();
        return addresses.length > 0 ? addresses[0].getHostAddress() : null;
    }

    private class MdnsListener implements ServiceListener {
        @Override
        public void serviceAdded(ServiceEvent event) {
            // the event carries no address yet: resolve it (blocking, so not on jmDNS's thread)
            scheduler.execute(() -> {
                ServiceInfo info = event.getDNS().getServiceInfo(event.getType(), event.getName(),
                        MDNS_RESOLVE_TIMEOUT_MS);
                if (info != null) {
                    announced(info, false);
                }
            });
        }

        @Override
        public void serviceRemoved(ServiceEvent event) {
            // a module going quiet says nothing; its thing goes OFFLINE through polling
        }

        @Override
        public void serviceResolved(ServiceEvent event) {
            ServiceInfo info = event.getInfo();
            scheduler.execute(() -> announced(info, false));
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
                logger.warn("mhi-wfrac: scan not started, scanSubnets invalid: {}", e.getMessage());
                return;
            }
            logger.debug("mhi-wfrac: scanning {} host(s) on port {}", hosts.size(), cfg.scanPort);
            scanner.scan(hosts, cfg.scanPort, Math.max(100, cfg.connectTimeout), Math.max(2, cfg.timeout) * 1000,
                    this::found);
            logger.debug("mhi-wfrac: scan finished");
        } finally {
            running.set(false);
        }
    }

    // ── results ──────────────────────────────────────────────────────────────

    private void found(NetworkScanner.Found found) {
        MhiWfracBridgeHandler bridge = thingHandler;
        bridge.unitFound(found);
        ThingUID bridgeUID = bridge.getThing().getUID();
        ThingUID uid = new ThingUID(THING_TYPE_AIRCON, bridgeUID,
                found.airconId.toLowerCase().replaceAll("[^a-z0-9_-]", ""));
        thingDiscovered(DiscoveryResultBuilder.create(uid).withThingType(THING_TYPE_AIRCON).withBridge(bridgeUID)
                .withProperties(Map.of(CONFIG_HOST, found.host, CONFIG_PORT, found.port, PROPERTY_AIRCON_ID,
                        found.airconId, WfracDevice.K_MAC, found.mac))
                .withRepresentationProperty(PROPERTY_AIRCON_ID).withLabel("WF-RAC " + found.host).build());
    }
}
