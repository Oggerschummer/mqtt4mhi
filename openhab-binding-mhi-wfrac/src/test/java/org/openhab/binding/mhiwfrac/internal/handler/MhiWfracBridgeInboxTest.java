/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;
import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.openhab.core.config.core.Configuration;
import org.openhab.core.config.discovery.DiscoveryResult;
import org.openhab.core.config.discovery.DiscoveryResultFlag;
import org.openhab.core.config.discovery.inbox.Inbox;
import org.openhab.core.config.discovery.inbox.InboxListener;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingStatus;
import org.openhab.core.thing.ThingStatusInfo;
import org.openhab.core.thing.ThingTypeUID;
import org.openhab.core.thing.ThingUID;
import org.openhab.core.thing.binding.ThingHandlerCallback;
import org.openhab.core.thing.binding.builder.BridgeBuilder;

/** The bridge shows how many of its air conditioners wait in the inbox, and nothing when none wait. */
class MhiWfracBridgeInboxTest {
    private static final ThingUID BRIDGE = new ThingUID(THING_TYPE_BRIDGE, "b1");
    private static final ThingUID OTHER_BRIDGE = new ThingUID(THING_TYPE_BRIDGE, "b2");

    private final List<DiscoveryResult> entries = new ArrayList<>();
    private final Inbox inbox = mock(Inbox.class);
    private final ThingHandlerCallback callback = mock(ThingHandlerCallback.class);
    private MhiWfracBridgeHandler handler;
    private InboxListener listener;

    private static DiscoveryResult result(ThingTypeUID type, ThingUID bridge, String id, DiscoveryResultFlag flag) {
        DiscoveryResult r = mock(DiscoveryResult.class);
        when(r.getThingTypeUID()).thenReturn(type);
        when(r.getBridgeUID()).thenReturn(bridge);
        when(r.getThingUID()).thenReturn(new ThingUID(type, bridge, id));
        when(r.getFlag()).thenReturn(flag);
        return r;
    }

    private static DiscoveryResult aircon(ThingUID bridge, String id, DiscoveryResultFlag flag) {
        return result(THING_TYPE_AIRCON, bridge, id, flag);
    }

    @BeforeEach
    void setUp() {
        when(inbox.stream()).thenAnswer(i -> entries.stream());
        Bridge bridge = BridgeBuilder.create(THING_TYPE_BRIDGE, BRIDGE).withConfiguration(new Configuration(Map.of()))
                .build();
        handler = new MhiWfracBridgeHandler(bridge, mock(MDNSClient.class), inbox);
        handler.setCallback(callback);
        handler.initialize();
        ArgumentCaptor<InboxListener> captor = ArgumentCaptor.forClass(InboxListener.class);
        verify(inbox, atLeastOnce()).addInboxListener(captor.capture());
        listener = captor.getValue();
    }

    @AfterEach
    void tearDown() {
        handler.dispose();
    }

    private ThingStatusInfo lastStatus() {
        ArgumentCaptor<ThingStatusInfo> captor = ArgumentCaptor.forClass(ThingStatusInfo.class);
        verify(callback, atLeastOnce()).statusUpdated(any(Thing.class), captor.capture());
        return captor.getValue();
    }

    @Test
    void countsOnlyNewAirconsOfThisBridge() {
        List<DiscoveryResult> list = List.of(aircon(BRIDGE, "a1", DiscoveryResultFlag.NEW),
                aircon(BRIDGE, "a2", DiscoveryResultFlag.NEW), aircon(BRIDGE, "a3", DiscoveryResultFlag.IGNORED),
                aircon(OTHER_BRIDGE, "a4", DiscoveryResultFlag.NEW),
                result(THING_TYPE_BRIDGE, BRIDGE, "x", DiscoveryResultFlag.NEW));
        assertEquals(2, MhiWfracBridgeHandler.pendingAircons(list.stream(), BRIDGE));
        assertEquals(0, MhiWfracBridgeHandler.pendingAircons(List.<DiscoveryResult> of().stream(), BRIDGE));
    }

    @Test
    void noTextWhileNothingWaits() {
        ThingStatusInfo s = lastStatus();
        assertEquals(ThingStatus.ONLINE, s.getStatus());
        assertNull(s.getDescription());
    }

    @Test
    void textFollowsTheInbox() {
        DiscoveryResult a1 = aircon(BRIDGE, "a1", DiscoveryResultFlag.NEW);
        entries.add(a1);
        listener.thingAdded(inbox, a1);
        assertEquals("@text/online.inbox-pending [\"1\"]", lastStatus().getDescription());

        DiscoveryResult a2 = aircon(BRIDGE, "a2", DiscoveryResultFlag.NEW);
        entries.add(a2);
        listener.thingAdded(inbox, a2);
        assertEquals("@text/online.inbox-pending [\"2\"]", lastStatus().getDescription());

        entries.clear();
        listener.thingRemoved(inbox, a1);
        ThingStatusInfo s = lastStatus();
        assertEquals(ThingStatus.ONLINE, s.getStatus());
        assertNull(s.getDescription());
    }

    @Test
    void statusIsOnlySetAgainWhenTheNumberChanges() {
        clearInvocations(callback);
        DiscoveryResult other = aircon(OTHER_BRIDGE, "a9", DiscoveryResultFlag.NEW);
        entries.add(other);
        listener.thingAdded(inbox, other); // another bridge
        DiscoveryResult own = aircon(BRIDGE, "a1", DiscoveryResultFlag.IGNORED);
        entries.add(own);
        listener.thingUpdated(inbox, own); // ignored: still 0
        verify(callback, never()).statusUpdated(any(Thing.class), any(ThingStatusInfo.class));
    }

    @Test
    void stopsWatchingOnDispose() {
        clearInvocations(inbox); // initialize() also removes the listener before adding it
        handler.dispose();
        verify(inbox).removeInboxListener(listener);
        clearInvocations(callback);
        DiscoveryResult a1 = aircon(BRIDGE, "a1", DiscoveryResultFlag.NEW);
        entries.add(a1);
        listener.thingAdded(inbox, a1);
        verify(callback, never()).statusUpdated(any(Thing.class), any(ThingStatusInfo.class));
    }
}
