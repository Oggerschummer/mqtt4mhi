/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.util.Collection;
import java.util.Set;
import java.util.stream.Stream;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.discovery.MhiWfracAirconDiscoveryService;
import org.openhab.binding.mhiwfrac.internal.discovery.NetworkScanner;
import org.openhab.core.config.discovery.DiscoveryResult;
import org.openhab.core.config.discovery.DiscoveryResultFlag;
import org.openhab.core.config.discovery.inbox.Inbox;
import org.openhab.core.config.discovery.inbox.InboxListener;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.ChannelUID;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingStatus;
import org.openhab.core.thing.ThingStatusDetail;
import org.openhab.core.thing.ThingUID;
import org.openhab.core.thing.binding.BaseBridgeHandler;
import org.openhab.core.thing.binding.ThingHandlerService;
import org.openhab.core.types.Command;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * WF-RAC bridge: holds the discovery settings (mDNS or network scan) and the defaults (poll interval,
 * timeout) of its aircon things, discovers units through {@link MhiWfracAirconDiscoveryService} and follows
 * IP changes of known units.
 * It has no connection of its own and is ONLINE when its configuration is valid. While air conditioners of this
 * bridge wait in the inbox, the ONLINE status carries their number ("New in inbox: 2"); with none it has no text.
 */
@NonNullByDefault
public class MhiWfracBridgeHandler extends BaseBridgeHandler {
    private final Logger logger = LoggerFactory.getLogger(MhiWfracBridgeHandler.class);
    private volatile MhiWfracBridgeConfiguration config = new MhiWfracBridgeConfiguration();
    private volatile boolean configValid;
    private volatile @Nullable MhiWfracAirconDiscoveryService discoveryService;
    private final MDNSClient mdnsClient;
    private final Inbox inbox;
    private final InboxListener inboxListener = new InboxListener() {
        @Override
        public void thingAdded(Inbox source, DiscoveryResult result) {
            inboxChanged(result);
        }

        @Override
        public void thingUpdated(Inbox source, DiscoveryResult result) {
            inboxChanged(result);
        }

        @Override
        public void thingRemoved(Inbox source, DiscoveryResult result) {
            inboxChanged(result);
        }
    };
    /** Number of waiting air conditioners shown in the status; -1 = no ONLINE status set yet. */
    private int shownPending = -1;
    /** True from a successful {@link #initialize()} until {@link #dispose()}: the inbox is watched. */
    private volatile boolean watchingInbox;

    public MhiWfracBridgeHandler(Bridge bridge, MDNSClient mdnsClient, Inbox inbox) {
        super(bridge);
        this.mdnsClient = mdnsClient;
        this.inbox = inbox;
    }

    @Override
    public void initialize() {
        MhiWfracBridgeConfiguration cfg = getConfigAs(MhiWfracBridgeConfiguration.class);
        if (cfg.scanSubnets.isBlank()) {
            cfg.scanSubnets = "auto";
        }
        boolean wasValid = configValid;
        configValid = false;
        if (!cfg.useMdns) {
            try {
                NetworkScanner.hostsFor(cfg.scanSubnets);
            } catch (IllegalArgumentException e) {
                updateStatus(ThingStatus.OFFLINE, ThingStatusDetail.CONFIGURATION_ERROR,
                        MhiWfracHandler.statusText("offline.conf-error-scan-subnets", e.getMessage()));
                return;
            }
        }
        boolean changed = wasValid;
        config = cfg;
        configValid = true;
        inbox.removeInboxListener(inboxListener); // initialize() runs again after each settings change
        inbox.addInboxListener(inboxListener);
        watchingInbox = true;
        updateOnlineStatus(true);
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
    public void dispose() {
        watchingInbox = false;
        inbox.removeInboxListener(inboxListener);
        super.dispose();
    }

    private void inboxChanged(DiscoveryResult result) {
        if (THING_TYPE_AIRCON.equals(result.getThingTypeUID())
                && getThing().getUID().equals(result.getBridgeUID())) {
            updateOnlineStatus(false);
        }
    }

    /**
     * Sets ONLINE with the number of air conditioners of this bridge waiting in the inbox as status text (none: no
     * text). Unless {@code force}, the status is only set again when the number changed.
     */
    private synchronized void updateOnlineStatus(boolean force) {
        if (!configValid || !watchingInbox) {
            return; // OFFLINE (invalid settings) or disposed
        }
        int pending = pendingAircons(inbox.stream(), getThing().getUID());
        if (!force && pending == shownPending) {
            return;
        }
        shownPending = pending;
        if (pending > 0) {
            updateStatus(ThingStatus.ONLINE, ThingStatusDetail.NONE,
                    MhiWfracHandler.statusText("online.inbox-pending", Integer.toString(pending)));
        } else {
            updateStatus(ThingStatus.ONLINE);
        }
    }

    /** Air conditioner offers of bridge {@code bridgeUID} waiting in the inbox (not ignored). */
    static int pendingAircons(Stream<DiscoveryResult> inboxEntries, ThingUID bridgeUID) {
        return (int) inboxEntries.filter(r -> THING_TYPE_AIRCON.equals(r.getThingTypeUID()))
                .filter(r -> bridgeUID.equals(r.getBridgeUID())).filter(r -> r.getFlag() == DiscoveryResultFlag.NEW)
                .count();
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
    public void setDiscoveryService(@Nullable MhiWfracAirconDiscoveryService service) {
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

    /**
     * Called by the discovery (mDNS or network scan) for every module found. With {@code followIpChanges}, a known
     * unit found at a new address gets its host updated.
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
