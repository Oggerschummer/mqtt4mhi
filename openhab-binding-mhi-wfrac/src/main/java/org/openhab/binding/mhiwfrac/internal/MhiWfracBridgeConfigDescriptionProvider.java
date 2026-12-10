/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.math.BigDecimal;
import java.net.URI;
import java.util.Collection;
import java.util.List;
import java.util.Locale;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.core.config.core.ConfigDescription;
import org.openhab.core.config.core.ConfigDescriptionBuilder;
import org.openhab.core.config.core.ConfigDescriptionParameter;
import org.openhab.core.config.core.ConfigDescriptionParameter.Type;
import org.openhab.core.config.core.ConfigDescriptionParameterBuilder;
import org.openhab.core.config.core.ConfigDescriptionParameterGroup;
import org.openhab.core.config.core.ConfigDescriptionParameterGroupBuilder;
import org.openhab.core.config.core.ConfigDescriptionProvider;
import org.openhab.core.thing.Thing;
import org.openhab.core.thing.ThingRegistry;
import org.openhab.core.thing.ThingUID;
import org.osgi.service.component.annotations.Activate;
import org.osgi.service.component.annotations.Component;
import org.osgi.service.component.annotations.Reference;

/**
 * Adds the network scan settings to a WF-RAC bridge whose mDNS discovery is switched off
 * ({@code useMdns = false}); with mDNS on they are hidden, because no scan runs.
 *
 * openHAB merges these parameters into the bridge's own config description ({@code thing:<bridge UID>}),
 * on top of the parameters of the bridge type in thing-types.xml. The UI reads that description when the
 * bridge page opens, so the scan settings appear (or go away) once the switch is saved and the page is
 * opened again. Settings already stored are kept either way.
 */
@Component(service = ConfigDescriptionProvider.class)
@NonNullByDefault
public class MhiWfracBridgeConfigDescriptionProvider implements ConfigDescriptionProvider {
    static final String GROUP_SCAN = "scan";

    static final ConfigDescriptionParameterGroup SCAN_GROUP = ConfigDescriptionParameterGroupBuilder.create(GROUP_SCAN)
            .withLabel("Network Scan").withDescription("Used only while \"Use mDNS Announcements\" is off.").build();

    static final List<ConfigDescriptionParameter> SCAN_PARAMETERS = List.of(
            ConfigDescriptionParameterBuilder.create("scanSubnets", Type.TEXT).withGroupName(GROUP_SCAN)
                    .withLabel("Subnets")
                    .withDescription("Networks searched for WF-RAC modules, separated by commas: \"auto\" (all IPv4 "
                            + "networks of the openHAB host; networks larger than /22 limited to the /24 around its "
                            + "own address), CIDR ranges (/20 to /32) or single IPv4 addresses. The default covers the "
                            + "openHAB host's networks and the two most common home networks 192.168.0.x and "
                            + "192.168.1.x. Add your range if the units are in another network, e.g. "
                            + "\"auto, 10.0.5.0/24\". Empty means \"auto\". At most 4096 hosts.")
                    .withDefault(DEFAULT_SCAN_SUBNETS).build(),
            ConfigDescriptionParameterBuilder.create("backgroundScan", Type.INTEGER).withGroupName(GROUP_SCAN)
                    .withLabel("Background Scan")
                    .withDescription("Interval of the automatic scan in minutes; 0 switches it off. A manual scan "
                            + "from the inbox is always possible. Also needs background discovery to be enabled in "
                            + "openHAB (on by default).")
                    .withMinimum(BigDecimal.ZERO).withMaximum(BigDecimal.valueOf(1440)).withUnit("min")
                    .withDefault("30").build(),
            ConfigDescriptionParameterBuilder.create("scanPort", Type.INTEGER).withGroupName(GROUP_SCAN)
                    .withLabel("Port").withDescription("TCP port of the local WF-RAC API that is probed on each host.")
                    .withMinimum(BigDecimal.ONE).withMaximum(BigDecimal.valueOf(65535))
                    .withDefault(String.valueOf(DEFAULT_PORT)).withAdvanced(true).build(),
            ConfigDescriptionParameterBuilder.create("connectTimeout", Type.INTEGER).withGroupName(GROUP_SCAN)
                    .withLabel("Connect Timeout")
                    .withDescription("How long the scan waits for the port of one host to accept a connection. "
                            + "Hosts that answer are then asked for their device info, with the timeout of the "
                            + "air conditioner defaults.")
                    .withMinimum(BigDecimal.valueOf(100)).withMaximum(BigDecimal.valueOf(10000)).withUnit("ms")
                    .withDefault("1500").withAdvanced(true).build());

    private final ThingRegistry thingRegistry;

    @Activate
    public MhiWfracBridgeConfigDescriptionProvider(@Reference ThingRegistry thingRegistry) {
        this.thingRegistry = thingRegistry;
    }

    @Override
    public Collection<ConfigDescription> getConfigDescriptions(@Nullable Locale locale) {
        return List.of(); // only bridge-specific descriptions, served on request
    }

    @Override
    public @Nullable ConfigDescription getConfigDescription(URI uri, @Nullable Locale locale) {
        if (!"thing".equals(uri.getScheme())) {
            return null;
        }
        Thing thing;
        try {
            thing = thingRegistry.get(new ThingUID(uri.getSchemeSpecificPart()));
        } catch (IllegalArgumentException e) {
            return null;
        }
        if (thing == null || !THING_TYPE_BRIDGE.equals(thing.getThingTypeUID())
                || useMdns(thing.getConfiguration().get(CONFIG_USE_MDNS))) {
            return null;
        }
        return ConfigDescriptionBuilder.create(uri).withParameterGroup(SCAN_GROUP).withParameters(SCAN_PARAMETERS)
                .build();
    }

    /** Value of {@code useMdns}: on unless explicitly false (missing = default = on). */
    static boolean useMdns(@Nullable Object value) {
        return !(Boolean.FALSE.equals(value) || "false".equalsIgnoreCase(String.valueOf(value)));
    }
}
