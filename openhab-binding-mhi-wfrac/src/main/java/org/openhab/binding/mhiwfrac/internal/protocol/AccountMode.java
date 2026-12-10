/*
 * mhi-wfrac openHAB binding. Ported from mqtt4mhi (wfrac.py / bridge.py 2.1.2).
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;

/**
 * Account management format of a WF-RAC module.
 *
 * <ul>
 * <li>{@code V1}: classic format, writes with apiVer 1.0 and the client's own operatorId.</li>
 * <li>{@code V2}: firmware from November 2026; writes with apiVer 2.0 and the unit's MAC as
 * operatorId/accountId, setAirconStat carries "opemode": 0.</li>
 * <li>{@code AWS}: unit takes no registration at all (WF-RAC-HTTPS 025/200); writes use
 * operatorId "aws".</li>
 * </ul>
 */
@NonNullByDefault
public enum AccountMode {
    V1("v1"),
    V2("v2"),
    AWS("aws");

    private final String id;

    AccountMode(String id) {
        this.id = id;
    }

    public String id() {
        return id;
    }

    /** Parses a stored id; {@code null} for empty or unknown values (= not determined yet). */
    public static @Nullable AccountMode parse(@Nullable String value) {
        if (value == null) {
            return null;
        }
        for (AccountMode m : values()) {
            if (m.id.equalsIgnoreCase(value.trim())) {
                return m;
            }
        }
        return null;
    }
}
