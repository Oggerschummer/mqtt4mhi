/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracBridgeHandler;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracHandler;
import org.openhab.core.i18n.TimeZoneProvider;
import org.openhab.core.thing.Bridge;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingTypeUID;
import org.openhab.core.thing.binding.BaseThingHandlerFactory;
import org.openhab.core.thing.binding.ThingHandler;
import org.osgi.service.component.ComponentContext;

/**
 * Creates handlers for aircon things. Declared in OSGI-INF/org.openhab.binding.mhiwfrac.handlerfactory.xml
 * (constructor injection of {@link TimeZoneProvider}).
 */
public class MhiWfracHandlerFactory extends BaseThingHandlerFactory {
    private final TimeZoneProvider timeZoneProvider;

    public MhiWfracHandlerFactory(TimeZoneProvider timeZoneProvider) {
        this.timeZoneProvider = timeZoneProvider;
    }

    @Override
    protected void activate(ComponentContext componentContext) {
        super.activate(componentContext);
    }

    @Override
    protected void deactivate(ComponentContext componentContext) {
        super.deactivate(componentContext);
    }

    @Override
    public boolean supportsThingType(ThingTypeUID thingTypeUID) {
        return MhiWfracBindingConstants.SUPPORTED_THING_TYPES.contains(thingTypeUID);
    }

    @Override
    protected ThingHandler createHandler(Thing thing) {
        if (MhiWfracBindingConstants.THING_TYPE_BRIDGE.equals(thing.getThingTypeUID()) && thing instanceof Bridge b) {
            return new MhiWfracBridgeHandler(b);
        }
        if (MhiWfracBindingConstants.THING_TYPE_AIRCON.equals(thing.getThingTypeUID())) {
            return new MhiWfracHandler(thing, timeZoneProvider);
        }
        return null;
    }
}
