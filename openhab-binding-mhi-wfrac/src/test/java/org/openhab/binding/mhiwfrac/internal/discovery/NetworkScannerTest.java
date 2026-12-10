/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import static org.junit.jupiter.api.Assertions.*;

import java.net.InetAddress;
import java.net.ServerSocket;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;

/** A cancelled scan returns, also with probes still waiting in the queue. */
class NetworkScannerTest {
    @Test
    void cancelledScanReturns() throws Exception {
        // a port that accepts connections but never answers: every probe waits for its timeout
        try (ServerSocket silent = new ServerSocket(0, 1000, InetAddress.getLoopbackAddress())) {
            NetworkScanner scanner = new NetworkScanner();
            List<String> hosts = Collections.nCopies(500, "127.0.0.1"); // far more than the scan threads
            CompletableFuture<Void> scan = CompletableFuture.runAsync(
                    () -> scanner.scan(hosts, silent.getLocalPort(), 1000, 30_000, f -> fail("nothing to find")));
            Thread.sleep(500);
            scanner.cancel();
            scan.get(10, TimeUnit.SECONDS); // hung forever before the fix
        }
    }
}
