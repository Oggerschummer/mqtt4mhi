/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

/** Configuration of the bridge: network scan and defaults for its aircon things. */
public class MhiWfracBridgeConfiguration {
    /**
     * Comma-separated subnets (CIDR), single IPv4 addresses and/or "auto" (the openHAB host's own
     * networks). Empty = "auto".
     */
    public String scanSubnets = MhiWfracBindingConstants.DEFAULT_SCAN_SUBNETS;
    public int scanPort = MhiWfracBindingConstants.DEFAULT_PORT;
    /** TCP connect timeout of the port probe in ms. */
    public int connectTimeout = 1500;
    /** Background scan interval in minutes; 0 = off. */
    public int backgroundScan = 30;
    /** Update the host of a known unit when the scan finds it at a new address. */
    public boolean followIpChanges = true;
    /** Default poll interval of the aircon things in s. */
    public int refreshInterval = 30;
    /** Default request timeout of the aircon things in s. */
    public int timeout = 10;
}
