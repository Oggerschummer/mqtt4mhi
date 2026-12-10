/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;

/** Configuration of an aircon thing. Empty optional values are taken from the bridge. */
@NonNullByDefault
public class MhiWfracConfiguration {
    public String host = "";
    public int port = MhiWfracBindingConstants.DEFAULT_PORT;
    /** Poll interval in seconds; null = bridge value. */
    public @Nullable Integer refreshInterval;
    /** Request timeout in seconds; null = bridge value. */
    public @Nullable Integer timeout;
    /** Optional fixed operator ID. */
    public String operatorId = "";
}
