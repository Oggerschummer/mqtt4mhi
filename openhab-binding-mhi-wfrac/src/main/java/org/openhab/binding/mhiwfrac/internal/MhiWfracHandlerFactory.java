/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracBridgeHandler;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracHandler;
import org.openhab.core.config.discovery.inbox.Inbox;
import org.openhab.core.i18n.TimeZoneProvider;
import org.openhab.core.io.transport.mdns.MDNSClient;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingTypeUID;
import org.openhab.core.thing.binding.BaseThingHandlerFactory;
import org.openhab.core.thing.binding.ThingHandler;
import org.openhab.core.thing.binding.ThingHandlerFactory;
import org.osgi.service.component.annotations.Activate;
import org.osgi.service.component.annotations.Component;
import org.osgi.service.component.annotations.Reference;

/**
 * Creates handlers for the bridge and aircon things.
 */
@Component(configurationPid = "binding.mhi-wfrac", service = ThingHandlerFactory.class)
@NonNullByDefault
public class MhiWfracHandlerFactory extends BaseThingHandlerFactory {
    private final TimeZoneProvider timeZoneProvider;
    private final MDNSClient mdnsClient;
    private final Inbox inbox;

    @Activate
    public MhiWfracHandlerFactory(@Reference TimeZoneProvider timeZoneProvider, @Reference MDNSClient mdnsClient,
            @Reference Inbox inbox) {
        this.timeZoneProvider = timeZoneProvider;
        this.mdnsClient = mdnsClient;
        this.inbox = inbox;
    }

    @Override
    public boolean supportsThingType(ThingTypeUID thingTypeUID) {
        return MhiWfracBindingConstants.SUPPORTED_THING_TYPES.contains(thingTypeUID);
    }

    @Override
    protected @Nullable ThingHandler createHandler(Thing thing) {
        if (MhiWfracBindingConstants.THING_TYPE_BRIDGE.equals(thing.getThingTypeUID()) && thing instanceof Bridge b) {
            return new MhiWfracBridgeHandler(b, mdnsClient, inbox);
        }
        if (MhiWfracBindingConstants.THING_TYPE_AIRCON.equals(thing.getThingTypeUID())) {
            return new MhiWfracHandler(thing, timeZoneProvider);
        }
        return null;
    }
}
