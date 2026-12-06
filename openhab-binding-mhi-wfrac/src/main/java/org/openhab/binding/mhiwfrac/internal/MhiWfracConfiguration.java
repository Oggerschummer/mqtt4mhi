/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

/** Configuration of an aircon thing. Empty optional values are taken from the bridge. */
public class MhiWfracConfiguration {
    public String host = "";
    public int port = MhiWfracBindingConstants.DEFAULT_PORT;
    /** Poll interval in seconds; null = bridge value. */
    public Integer refreshInterval;
    /** Request timeout in seconds; null = bridge value. */
    public Integer timeout;
    /** Optional fixed operator ID. */
    public String operatorId = "";
}
