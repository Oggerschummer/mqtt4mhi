/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import org.eclipse.jdt.annotation.NonNull;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracBridgeHandler;
import org.openhab.binding.mhiwfrac.internal.protocol.WfracDevice;
import org.openhab.core.config.discovery.AbstractThingHandlerDiscoveryService;
import org.openhab.core.config.discovery.DiscoveryResultBuilder;
import org.openhab.core.thing.ThingUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Network scan of one bridge, with the bridge's settings (subnets, port, connect timeout, interval).
 * Created by openHAB for each bridge handler ({@link MhiWfracBridgeHandler#getServices()}).
 *
 * A scan starts by itself shortly after the bridge goes ONLINE and after each change of its settings
 * ({@link #scanSoon()}). Background scan: checked every minute; a scan runs when the bridge's
 * {@code backgroundScan} interval (minutes, 0 = off) has passed since the last one.
 */
public class MhiWfracAirconDiscoveryService
        extends AbstractThingHandlerDiscoveryService<@NonNull MhiWfracBridgeHandler> {
    private static final int SCAN_TIMEOUT_S = 120;
    private static final int SCAN_SOON_DELAY_S = 10;

    private final Logger logger = LoggerFactory.getLogger(MhiWfracAirconDiscoveryService.class);
    private final NetworkScanner scanner = new NetworkScanner();
    private final AtomicBoolean running = new AtomicBoolean();
    private volatile ScheduledFuture<?> backgroundJob;
    private volatile ScheduledFuture<?> soonJob;
    private volatile long lastScan;

    public MhiWfracAirconDiscoveryService() {
        super(MhiWfracBridgeHandler.class, Set.of(THING_TYPE_AIRCON), SCAN_TIMEOUT_S, true);
    }

    @Override
    public void initialize() {
        super.initialize();
        thingHandler.setDiscoveryService(this);
        scanSoon();
    }

    /** Starts a scan in a few seconds (bridge ONLINE, settings changed); repeated calls are combined. */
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
        scanner.cancel();
        super.dispose();
    }

    private void backgroundTick() {
        MhiWfracBridgeConfiguration cfg = thingHandler.getBridgeConfig();
        if (cfg.backgroundScan > 0
                && System.currentTimeMillis() - lastScan >= TimeUnit.MINUTES.toMillis(cfg.backgroundScan)) {
            scan();
        }
    }

    private void scan() {
        if (!running.compareAndSet(false, true)) {
            logger.debug("Scan already running");
            return;
        }
        try {
            lastScan = System.currentTimeMillis();
            MhiWfracBridgeHandler bridge = thingHandler;
            MhiWfracBridgeConfiguration cfg = bridge.getBridgeConfig();
            List<String> hosts;
            try {
                hosts = NetworkScanner.hostsFor(cfg.scanSubnets);
            } catch (IllegalArgumentException e) {
                logger.warn("mhi-wfrac: scan not started, scanSubnets invalid: {}", e.getMessage());
                return;
            }
            logger.debug("mhi-wfrac: scanning {} host(s) on port {}", hosts.size(), cfg.scanPort);
            ThingUID bridgeUID = bridge.getThing().getUID();
            scanner.scan(hosts, cfg.scanPort, Math.max(100, cfg.connectTimeout), Math.max(2, cfg.timeout) * 1000,
                    found -> {
                        bridge.unitFound(found);
                        ThingUID uid = new ThingUID(THING_TYPE_AIRCON, bridgeUID,
                                found.airconId.toLowerCase().replaceAll("[^a-z0-9_-]", ""));
                        thingDiscovered(DiscoveryResultBuilder.create(uid).withThingType(THING_TYPE_AIRCON)
                                .withBridge(bridgeUID)
                                .withProperties(Map.of(CONFIG_HOST, found.host, CONFIG_PORT, found.port,
                                        PROPERTY_AIRCON_ID, found.airconId, WfracDevice.K_MAC, found.mac))
                                .withRepresentationProperty(PROPERTY_AIRCON_ID).withLabel("WF-RAC " + found.host)
                                .build());
                    });
            logger.debug("mhi-wfrac: scan finished");
        } finally {
            running.set(false);
        }
    }
}
