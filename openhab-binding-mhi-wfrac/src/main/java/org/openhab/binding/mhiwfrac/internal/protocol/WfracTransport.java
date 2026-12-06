/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import java.io.IOException;

import com.google.gson.JsonObject;

/** Sends one command body to a WF-RAC module and returns its JSON answer. */
public interface WfracTransport {
    JsonObject post(String command, JsonObject body, int timeoutMs) throws IOException;
}
