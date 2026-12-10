/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.net.URI;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.openhab.core.config.core.ConfigDescription;
import org.openhab.core.config.core.ConfigDescriptionParameter;
import org.openhab.core.config.core.Configuration;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingRegistry;
import org.openhab.core.thing.ThingTypeUID;
import org.openhab.core.thing.ThingUID;

/** The network scan settings appear only on a bridge whose mDNS discovery is switched off. */
class MhiWfracBridgeConfigDescriptionProviderTest {
    private static final ThingUID BRIDGE_UID = new ThingUID(THING_TYPE_BRIDGE, "b1");
    private static final URI BRIDGE_URI = URI.create("thing:" + BRIDGE_UID);

    private final ThingRegistry registry = mock(ThingRegistry.class);
    private final MhiWfracBridgeConfigDescriptionProvider provider = new MhiWfracBridgeConfigDescriptionProvider(
            registry);

    private void thing(ThingUID uid, ThingTypeUID type, Map<String, Object> config) {
        Thing t = mock(Thing.class);
        when(t.getThingTypeUID()).thenReturn(type);
        when(t.getConfiguration()).thenReturn(new Configuration(new HashMap<>(config)));
        when(registry.get(uid)).thenReturn(t);
    }

    private static List<String> names(ConfigDescription d) {
        return d.getParameters().stream().map(ConfigDescriptionParameter::getName).toList();
    }

    @Test
    void mdnsOnByDefaultHidesScanSettings() {
        thing(BRIDGE_UID, THING_TYPE_BRIDGE, Map.of());
        assertNull(provider.getConfigDescription(BRIDGE_URI, null));
    }

    @Test
    void mdnsOnHidesScanSettings() {
        thing(BRIDGE_UID, THING_TYPE_BRIDGE, Map.of(CONFIG_USE_MDNS, true));
        assertNull(provider.getConfigDescription(BRIDGE_URI, null));
    }

    @Test
    void mdnsOffShowsScanSettings() {
        thing(BRIDGE_UID, THING_TYPE_BRIDGE, Map.of(CONFIG_USE_MDNS, false));
        ConfigDescription d = provider.getConfigDescription(BRIDGE_URI, null);
        assertNotNull(d);
        assertEquals(BRIDGE_URI, d.getUID());
        assertEquals(List.of("scanSubnets", "backgroundScan", "scanPort", "connectTimeout"), names(d));
        assertEquals(List.of("scan"), d.getParameterGroups().stream().map(g -> g.getName()).toList());
        assertTrue(d.getParameters().stream().allMatch(p -> "scan".equals(p.getGroupName())));
    }

    @Test
    void mdnsOffAsTextShowsScanSettings() {
        // .things files and the REST API may hand the value over as text
        thing(BRIDGE_UID, THING_TYPE_BRIDGE, Map.of(CONFIG_USE_MDNS, "false"));
        assertNotNull(provider.getConfigDescription(BRIDGE_URI, null));
    }

    @Test
    void otherThingsAndUrisGetNothing() {
        ThingUID aircon = new ThingUID(THING_TYPE_AIRCON, BRIDGE_UID, "a1");
        thing(aircon, THING_TYPE_AIRCON, Map.of(CONFIG_USE_MDNS, false));
        assertNull(provider.getConfigDescription(URI.create("thing:" + aircon), null));
        assertNull(provider.getConfigDescription(URI.create("thing:mhi-wfrac:bridge:unknown"), null));
        assertNull(provider.getConfigDescription(URI.create("thing-type:mhi-wfrac:bridge"), null));
        assertNull(provider.getConfigDescription(URI.create("thing:not-a-uid"), null));
        assertTrue(provider.getConfigDescriptions(null).isEmpty());
    }

    @Test
    void scanDefaultsMatchBridgeConfiguration() {
        MhiWfracBridgeConfiguration cfg = new MhiWfracBridgeConfiguration();
        Map<String, String> defaults = new HashMap<>();
        MhiWfracBridgeConfigDescriptionProvider.SCAN_PARAMETERS.forEach(p -> defaults.put(p.getName(), p.getDefault()));
        assertEquals(cfg.scanSubnets, defaults.get("scanSubnets"));
        assertEquals(String.valueOf(cfg.backgroundScan), defaults.get("backgroundScan"));
        assertEquals(String.valueOf(cfg.scanPort), defaults.get("scanPort"));
        assertEquals(String.valueOf(cfg.connectTimeout), defaults.get("connectTimeout"));
        assertTrue(cfg.useMdns);
    }
}
