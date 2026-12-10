/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.lang.reflect.Field;
import java.math.BigDecimal;
import java.time.ZoneId;
import java.util.Map;
import java.util.concurrent.ScheduledFuture;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.openhab.binding.mhiwfrac.internal.MhiWfracBridgeConfiguration;
import org.openhab.core.config.core.Configuration;
import org.openhab.core.i18n.TimeZoneProvider;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingStatus;
import org.openhab.core.thing.ThingStatusDetail;
import org.openhab.core.thing.ThingStatusInfo;
import org.openhab.core.thing.ThingUID;
import org.openhab.core.thing.binding.ThingHandlerCallback;
import org.openhab.core.thing.binding.builder.BridgeBuilder;
import org.openhab.core.thing.binding.builder.ThingBuilder;

/** One poll job per handler at most, and none after dispose(). */
class MhiWfracHandlerLifecycleTest {
    private MhiWfracHandler handler;

    @BeforeEach
    void setUp() {
        Bridge bridge = BridgeBuilder.create(THING_TYPE_BRIDGE, "b1").build();
        bridge.setStatusInfo(new ThingStatusInfo(ThingStatus.ONLINE, ThingStatusDetail.NONE, null));
        MhiWfracBridgeHandler bridgeHandler = mock(MhiWfracBridgeHandler.class);
        when(bridgeHandler.getBridgeConfig()).thenReturn(new MhiWfracBridgeConfiguration());
        bridge.setHandler(bridgeHandler);
        // nothing listens on the discard port: polls fail at once without touching the network
        Thing thing = ThingBuilder.create(THING_TYPE_AIRCON, new ThingUID(THING_TYPE_AIRCON, bridge.getUID(), "a1"))
                .withBridge(bridge.getUID())
                .withConfiguration(
                        new Configuration(Map.of(CONFIG_HOST, "127.0.0.1", CONFIG_PORT, BigDecimal.valueOf(9))))
                .build();
        TimeZoneProvider tz = mock(TimeZoneProvider.class);
        when(tz.getTimeZone()).thenReturn(ZoneId.of("UTC"));
        ThingHandlerCallback callback = mock(ThingHandlerCallback.class);
        when(callback.getBridge(bridge.getUID())).thenReturn(bridge);
        handler = new MhiWfracHandler(thing, tz);
        handler.setCallback(callback);
    }

    @AfterEach
    void tearDown() {
        handler.dispose();
    }

    private ScheduledFuture<?> pollJob() throws ReflectiveOperationException {
        Field f = MhiWfracHandler.class.getDeclaredField("pollJob");
        f.setAccessible(true);
        return (ScheduledFuture<?>) f.get(handler);
    }

    @Test
    void initializeAfterEarlyRestartLeavesOneJob() throws ReflectiveOperationException {
        handler.restart(); // the bridge went ONLINE while the thing was initialising
        ScheduledFuture<?> first = pollJob();
        assertNotNull(first);

        handler.initialize();
        ScheduledFuture<?> second = pollJob();
        assertNotSame(first, second);
        assertTrue(first.isCancelled(), "the earlier poll job must be cancelled");

        handler.dispose();
        assertTrue(second.isCancelled());
        assertNull(pollJob());
    }

    @Test
    void restartAfterDisposeStartsNothing() throws ReflectiveOperationException {
        handler.initialize();
        handler.dispose();
        handler.restart(); // late restart from the bridge or an IP change
        assertNull(pollJob());
    }

    @Test
    void initializeAfterDisposeStartsAgain() throws ReflectiveOperationException {
        // openHAB's default configuration update: dispose() and initialize() on the same handler
        handler.initialize();
        handler.dispose();
        handler.initialize();
        assertNotNull(pollJob());
    }
}
