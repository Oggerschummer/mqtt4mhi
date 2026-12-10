/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import java.util.Set;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.openhab.core.thing.ThingTypeUID;

/** Binding-wide constants. */
@NonNullByDefault
public final class MhiWfracBindingConstants {
    public static final String BINDING_ID = "mhi-wfrac";
    public static final ThingTypeUID THING_TYPE_BRIDGE = new ThingTypeUID(BINDING_ID, "bridge");
    public static final ThingTypeUID THING_TYPE_AIRCON = new ThingTypeUID(BINDING_ID, "aircon");
    public static final Set<ThingTypeUID> SUPPORTED_THING_TYPES = Set.of(THING_TYPE_BRIDGE, THING_TYPE_AIRCON);
    /** Default scan range: the openHAB host's own networks plus the two most common home networks. */
    public static final String DEFAULT_SCAN_SUBNETS = "auto, 192.168.0.0/24, 192.168.1.0/24";

    public static final int DEFAULT_PORT = 51443;

    /** mDNS service type the WF-RAC modules announce themselves with (host name {@code <mac>.local}). */
    public static final String MDNS_SERVICE_TYPE = "_beaver._tcp.local.";

    // bridge config parameters
    public static final String CONFIG_USE_MDNS = "useMdns";

    // config parameters
    public static final String CONFIG_HOST = "host";
    public static final String CONFIG_PORT = "port";
    public static final String PROPERTY_AIRCON_ID = "airconId";

    // channels
    public static final String CH_POWER = "power";
    public static final String CH_HVAC_MODE = "hvac-mode";
    public static final String CH_MODE = "mode";
    public static final String CH_TARGET_TEMPERATURE = "target-temperature";
    public static final String CH_FAN = "fan";
    public static final String CH_VANE_VERTICAL = "vane-vertical";
    public static final String CH_VANE_HORIZONTAL = "vane-horizontal";
    public static final String CH_AUTO_3D = "auto-3d";
    public static final String CH_INDOOR_TEMPERATURE = "indoor-temperature";
    public static final String CH_OUTDOOR_TEMPERATURE = "outdoor-temperature";
    public static final String CH_ENERGY_RUN = "energy-run";
    public static final String CH_ENERGY_TOTAL = "energy-total";
    public static final String CH_ERROR_CODE = "error-code";
    public static final String CH_RAW = "raw";

    private MhiWfracBindingConstants() {
    }
}
