/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.util.Collection;
import java.util.Set;

import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracAirconDiscoveryService;
import org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.ChannelUID;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingStatus;
import org.openhab.core.thing.ThingStatusDetail;
import org.openhab.core.thing.binding.BaseBridgeHandler;
import org.openhab.core.thing.binding.ThingHandler;
import org.openhab.core.thing.binding.ThingHandlerService;
import org.openhab.core.types.Command;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * WF-RAC bridge: holds the discovery settings (mDNS or network scan) and the defaults (poll interval,
 * timeout) of its aircon things, discovers units through {@link MhiWfracAirconDiscoveryService} and follows
 * IP changes of known units.
 * It has no connection of its own and is ONLINE when its configuration is valid.
 */
public class MhiWfracBridgeHandler extends BaseBridgeHandler {
    private final Logger logger = LoggerFactory.getLogger(MhiWfracBridgeHandler.class);
    private volatile MhiWfracBridgeConfiguration config = new MhiWfracBridgeConfiguration();
    private volatile boolean configValid;
    private volatile MhiWfracAirconDiscoveryService discoveryService;
    private final MDNSClient mdnsClient;

    public MhiWfracBridgeHandler(Bridge bridge, MDNSClient mdnsClient) {
        super(bridge);
        this.mdnsClient = mdnsClient;
    }

    @Override
    public void initialize() {
        MhiWfracBridgeConfiguration cfg = getConfigAs(MhiWfracBridgeConfiguration.class);
        if (cfg.scanSubnets == null || cfg.scanSubnets.isBlank()) {
            cfg.scanSubnets = "auto";
        }
        boolean wasValid = configValid;
        configValid = false;
        if (!cfg.useMdns) {
            try {
                NetworkScanner.hostsFor(cfg.scanSubnets);
            } catch (IllegalArgumentException e) {
                updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.CONFIGURATION_ERROR,
                        "scanSubnets: " + e.getMessage());
                return;
            }
        }
        boolean changed = wasValid;
        config = cfg;
        configValid = true;
        updateOnlineStatus();
        MhiWfracAirconDiscoveryService ds = discoveryService;
        if (ds != null) {
            ds.applySettings(); // (new) settings: switch mDNS / scan and look for units right away
        }
        if (changed) {
            // settings changed: running aircon things take over the new defaults
            for (Thing child : getThing().getThings()) {
                if (child.getHandler() instanceof MhiWfracHandler handler
                        && child.getStatus() != ThingStatus.UNINITIALIZED) {
                    scheduler.execute(handler::restart);
                }
            }
        }
    }

    @Override
    public void handleCommand(ChannelUID channelUID, Command command) {
        // no channels
    }

    @Override
    public Collection<Class<? extends ThingHandlerService>> getServices() {
        return Set.of(MhiWfracAirconDiscoveryService.class);
    }

    /** Set by the discovery service of this bridge (null when it goes away). */
    public void setDiscoveryService(MhiWfracAirconDiscoveryService service) {
        discoveryService = service;
    }

    /** openHAB's shared mDNS client, used by the discovery service when {@code useMdns} is on. */
    public MDNSClient getMdnsClient() {
        return mdnsClient;
    }

    /** Current bridge settings (defaults applied). */
    public MhiWfracBridgeConfiguration getBridgeConfig() {
        return config;
    }

    @Override
    public void childHandlerInitialized(ThingHandler childHandler, Thing childThing) {
        updateOnlineStatus();
    }

    @Override
    public void childHandlerDisposed(ThingHandler childHandler, Thing childThing) {
        updateOnlineStatus();
    }

    private void updateOnlineStatus() {
        if (!configValid) {
            return; // keep the configuration error until initialize() succeeds
        }
        long count = getThing().getThings().stream().filter(t -> THING_TYPE_AIRCON.equals(t.getThingTypeUID())).count();
        updateStatus(ThingStatus.ONLINE, ThingStatusDetail.NONE, count + (count == 1 ? " Klimagerät" : " Klimageräte"));
    }

    /**
     * Called by the discovery (mDNS or network scan) for every module found. With {@code followIpChanges}, a known unit
     * found at a
     * new address gets its host updated.
     */
    public void unitFound(NetworkScanner.Found found) {
        if (!config.followIpChanges) {
            return;
        }
        for (Thing child : getThing().getThings()) {
            String id = child.getProperties().get(PROPERTY_AIRCON_ID);
            if (id != null && id.equalsIgnoreCase(found.airconId)
                    && child.getHandler() instanceof MhiWfracHandler handler) {
                if (handler.followAddress(found.host, found.port)) {
                    logger.info("{}: {} found at new address {}:{}", child.getUID(), found.airconId, found.host,
                            found.port);
                }
            }
        }
    }
}
