/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.lang.reflect.Field;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracBridgeHandler;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.binding.builder.BridgeBuilder;

/** The mDNS listener and thread go away with the service and do not come back. */
class MhiWfracAirconDiscoveryServiceTest {
    private final MDNSClient mdns = mock(MDNSClient.class);
    private final MhiWfracBridgeConfiguration config = new MhiWfracBridgeConfiguration();
    private final MhiWfracAirconDiscoveryService service = new MhiWfracAirconDiscoveryService();

    @BeforeEach
    void setUp() {
        Bridge bridge = BridgeBuilder.create(THING_TYPE_BRIDGE, "b1").build();
        MhiWfracBridgeHandler handler = mock(MhiWfracBridgeHandler.class);
        when(handler.getBridgeConfig()).thenReturn(config);
        when(handler.getMdnsClient()).thenReturn(mdns);
        when(handler.getThing()).thenReturn(bridge);
        service.setThingHandler(handler);
    }

    @AfterEach
    void tearDown() {
        service.dispose();
    }

    private Object mdnsExecutor() throws ReflectiveOperationException {
        Field f = MhiWfracAirconDiscoveryService.class.getDeclaredField("mdnsExecutor");
        f.setAccessible(true);
        return f.get(service);
    }

    @Test
    void disposeRemovesListenerAndThread() throws ReflectiveOperationException {
        service.initialize();
        verify(mdns).addServiceListener(eq(MDNS_SERVICE_TYPE), any());
        assertNotNull(mdnsExecutor());

        service.dispose();
        verify(mdns).removeServiceListener(eq(MDNS_SERVICE_TYPE), any());
        assertNull(mdnsExecutor());
    }

    @Test
    void scanAfterDisposeDoesNotListenAgain() throws ReflectiveOperationException {
        service.initialize();
        service.dispose();
        // a manual scan or scanSoon() job queued before dispose() runs afterwards
        service.scan();

        verify(mdns, times(1)).addServiceListener(eq(MDNS_SERVICE_TYPE), any());
        verify(mdns, times(1)).removeServiceListener(eq(MDNS_SERVICE_TYPE), any());
        assertNull(mdnsExecutor());
    }

    @Test
    void switchingMdnsOffRemovesListenerAndThread() throws ReflectiveOperationException {
        service.initialize();
        config.useMdns = false;
        service.applySettings();

        verify(mdns).removeServiceListener(eq(MDNS_SERVICE_TYPE), any());
        assertNull(mdnsExecutor());
    }
}
