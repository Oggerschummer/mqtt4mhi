/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.security.SecureRandom;
import java.time.Instant;
import java.util.Map;
import java.util.Set;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.core.common.registry.RegistryChangeListener;
import org.openhab.core.config.discovery.AbstractDiscoveryService;
import org.openhab.core.config.discovery.DiscoveryResult;
import org.openhab.core.config.discovery.DiscoveryResultBuilder;
import org.openhab.core.config.discovery.DiscoveryService;
import org.openhab.core.config.discovery.inbox.Inbox;
import org.openhab.core.storage.Storage;
import org.openhab.core.storage.StorageService;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingRegistry;
import org.openhab.core.thing.ThingUID;
import org.osgi.service.component.annotations.Activate;
import org.osgi.service.component.annotations.Component;
import org.osgi.service.component.annotations.Deactivate;
import org.osgi.service.component.annotations.Modified;
import org.osgi.service.component.annotations.Reference;

/**
 * Offers the WF-RAC bridge in the inbox as long as no WF-RAC bridge exists (whatever its ID). The bridge
 * has no network address of its own; it holds the scan settings and the defaults of its air
 * conditioners. Its ID (10 hex digits) is created once and kept in openHAB's storage (JSON DB in
 * userdata), so it stays the same across restarts (it does not depend on openHAB's uuid file).
 */
@Component(configurationPid = "discovery.mhi-wfrac", service = DiscoveryService.class)
@NonNullByDefault
public class MhiWfracBridgeDiscoveryService extends AbstractDiscoveryService {
    private final ThingRegistry thingRegistry;
    private final Inbox inbox;
    private final Storage<String> storage;
    static final String STORAGE_NAME = "org.openhab.binding.mhiwfrac";
    static final String KEY_BRIDGE_ID = "bridgeId";
    private final RegistryChangeListener<Thing> listener = new RegistryChangeListener<>() {
        @Override
        public void added(Thing element) {
            if (THING_TYPE_BRIDGE.equals(element.getThingTypeUID())) {
                withdraw(null);
            }
        }

        @Override
        public void removed(Thing element) {
            if (THING_TYPE_BRIDGE.equals(element.getThingTypeUID())) {
                offer();
            }
        }

        @Override
        public void updated(Thing oldElement, Thing element) {
        }
    };

    @Activate
    public MhiWfracBridgeDiscoveryService(@Reference ThingRegistry thingRegistry, @Reference Inbox inbox,
            @Reference StorageService storageService) {
        super(Set.of(THING_TYPE_BRIDGE), 5, true);
        this.thingRegistry = thingRegistry;
        this.inbox = inbox;
        this.storage = storageService.getStorage(STORAGE_NAME, MhiWfracBridgeDiscoveryService.class.getClassLoader());
    }

    @Override
    @Activate
    protected void activate(@Nullable Map<String, Object> config) {
        thingRegistry.addRegistryChangeListener(listener);
        super.activate(config);
    }

    @Override
    @Modified
    protected void modified(@Nullable Map<String, Object> config) { // @Modified: config changes are applied, not
                                                                    // restarted
        super.modified(config);
    }

    @Override
    @Deactivate
    protected void deactivate() {
        thingRegistry.removeRegistryChangeListener(listener);
        super.deactivate();
    }

    @Override
    protected void startScan() {
        offer();
    }

    @Override
    protected void startBackgroundDiscovery() {
        offer();
    }

    /** Stored bridge ID; created on first use. */
    synchronized String bridgeId() {
        String id = storage.get(KEY_BRIDGE_ID);
        if (id == null || !isValidId(id)) {
            id = newId();
            storage.put(KEY_BRIDGE_ID, id);
        }
        return id;
    }

    /** Random ID of 10 hex digits, like the IDs the Main UI creates for things. */
    public static String newId() {
        byte[] b = new byte[5];
        new SecureRandom().nextBytes(b);
        StringBuilder sb = new StringBuilder();
        for (byte x : b) {
            sb.append(String.format("%02x", x & 0xFF));
        }
        return sb.toString();
    }

    public static boolean isValidId(String id) {
        return id.matches("[\\w-]+");
    }

    private boolean bridgeExists() {
        return thingRegistry.stream().anyMatch(t -> THING_TYPE_BRIDGE.equals(t.getThingTypeUID()));
    }

    private void offer() {
        if (bridgeExists()) {
            withdraw(null);
            return;
        }
        ThingUID uid = new ThingUID(THING_TYPE_BRIDGE, bridgeId());
        withdraw(uid); // drop stale offers, e.g. "local" of earlier builds
        thingDiscovered(
                DiscoveryResultBuilder.create(uid).withThingType(THING_TYPE_BRIDGE).withLabel("WF-RAC Bridge").build());
    }

    /** Removes bridge offers from the inbox, except {@code keep}. */
    private void withdraw(@Nullable ThingUID keep) {
        removeOlderResults(Instant.now().plusSeconds(1));
        inbox.stream().filter(r -> THING_TYPE_BRIDGE.equals(r.getThingTypeUID())).map(DiscoveryResult::getThingUID)
                .filter(u -> !u.equals(keep)).toList().forEach(inbox::remove);
    }
}
