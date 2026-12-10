/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

/** Gives tests in other packages access to package-private helpers of the handler. */
public final class MhiWfracHandlerTestAccess {
    private MhiWfracHandlerTestAccess() {
    }

    public static String statusText(String key, String arg) {
        return MhiWfracHandler.statusText(key, arg);
    }
}
