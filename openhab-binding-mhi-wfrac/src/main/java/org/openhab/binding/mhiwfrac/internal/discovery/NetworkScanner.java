/*
 * mhi-wfrac openHAB binding. Scan ported from mqtt4mhi (discovery.py 2.1.2).
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.discovery;

import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.openhab.binding.mhiwfrac.internal.protocol.HttpWfracTransport;
import org.openhab.binding.mhiwfrac.internal.protocol.WfracClient;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.gson.JsonObject;

/**
 * Probes hosts on the WF-RAC port. A host counts as WF-RAC module only if it answers getDeviceInfo with
 * an airconId. Independent of openHAB so it can be tested.
 */
@NonNullByDefault
public class NetworkScanner {
    /** Upper bound of hosts per scan (a /20). */
    public static final int MAX_HOSTS = 4096;
    /** Local networks larger than this prefix are limited to the /24 around the own address. */
    static final int MIN_LOCAL_PREFIX = 22;
    private static final int THREADS = 64;

    /** One module found by the scan. */
    public static final class Found {
        public final String host;
        public final int port;
        public final String airconId;
        public final String mac;

        public Found(String host, int port, String airconId, String mac) {
            this.host = host;
            this.port = port;
            this.airconId = airconId;
            this.mac = mac;
        }
    }

    private final Logger logger = LoggerFactory.getLogger(NetworkScanner.class);
    private volatile @Nullable ExecutorService pool;

    /**
     * Scans {@code hosts} and reports each module as soon as it is found.
     *
     * @param probeTimeoutMs time the module may take to answer getDeviceInfo
     */
    public void scan(List<String> hosts, int port, int connectTimeoutMs, int probeTimeoutMs, Consumer<Found> found) {
        ExecutorService p = Executors.newFixedThreadPool(THREADS, r -> {
            Thread t = new Thread(r, "mhi-wfrac-scan");
            t.setDaemon(true);
            return t;
        });
        pool = p;
        try {
            List<Future<?>> futures = new ArrayList<>();
            for (String h : hosts) {
                futures.add(p.submit(() -> {
                    Found f = probe(h, port, connectTimeoutMs, probeTimeoutMs);
                    if (f != null) {
                        found.accept(f);
                    }
                }));
            }
            for (Future<?> f : futures) {
                if (!await(p, f)) {
                    // cancelled: probes dropped from the queue by shutdownNow() would never complete
                    futures.forEach(x -> x.cancel(true));
                    break;
                }
            }
        } finally {
            p.shutdownNow();
            try {
                p.awaitTermination(2, TimeUnit.SECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            pool = null;
        }
    }

    /** Waits for one probe; false once the scan was cancelled. */
    private static boolean await(ExecutorService p, Future<?> f) {
        while (true) {
            try {
                f.get(500, TimeUnit.MILLISECONDS);
                return true;
            } catch (TimeoutException e) {
                if (p.isShutdown()) {
                    return false;
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            } catch (ExecutionException | CancellationException e) {
                return !p.isShutdown(); // failed probe: ignore
            }
        }
    }

    /** Aborts a running scan; {@link #scan} returns within a few seconds. */
    public void cancel() {
        ExecutorService p = pool;
        if (p != null) {
            p.shutdownNow();
        }
    }

    @Nullable
    Found probe(String host, int port, int connectTimeoutMs, int probeTimeoutMs) {
        try (Socket s = new Socket()) {
            s.connect(new InetSocketAddress(host, port), connectTimeoutMs);
        } catch (IOException e) {
            return null;
        }
        try {
            WfracClient c = new WfracClient(new HttpWfracTransport(host, port), "probe", "probe", probeTimeoutMs);
            JsonObject info = c.getDeviceInfo();
            String airconId = WfracClient.airconId(info);
            if (airconId.isEmpty()) {
                logger.debug("{}:{} has the port open but answered getDeviceInfo without an airconId", host, port);
                return null;
            }
            logger.debug("WF-RAC found at {}:{} airconId={}", host, port, airconId);
            return new Found(host, port, airconId, WfracClient.mac(info));
        } catch (IOException | RuntimeException e) {
            logger.debug("getDeviceInfo probe {}:{} failed: {}", host, port, e.toString());
            return null;
        }
    }

    // ── host lists ───────────────────────────────────────────────────────────

    /**
     * Hosts of the configured subnets: comma/space-separated CIDR ranges, single IPv4 addresses and/or
     * {@code auto} (the local IPv4 networks). Empty = {@code auto}.
     *
     * @throws IllegalArgumentException on a malformed entry or more than {@link #MAX_HOSTS} hosts
     */
    public static List<String> hostsFor(@Nullable String subnets) {
        if (subnets == null || subnets.isBlank()) {
            return localHosts();
        }
        Set<String> out = new LinkedHashSet<>();
        for (String raw : subnets.split("[,;\\s]+")) {
            String entry = raw.trim();
            if (entry.isEmpty()) {
                continue;
            }
            if ("auto".equalsIgnoreCase(entry)) {
                out.addAll(localHosts());
                if (out.size() > MAX_HOSTS) {
                    throw new IllegalArgumentException("more than " + MAX_HOSTS + " hosts");
                }
                continue;
            }
            String[] parts = entry.split("/");
            byte[] addr = parseIPv4(parts[0]);
            if (addr == null || parts.length > 2) {
                throw new IllegalArgumentException("not an IPv4 address, subnet or 'auto': " + entry);
            }
            if (parts.length == 1) {
                out.add(parts[0]);
                continue;
            }
            int prefix;
            try {
                prefix = Integer.parseInt(parts[1]);
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("invalid prefix: " + entry);
            }
            if (prefix < 20 || prefix > 32) {
                throw new IllegalArgumentException("prefix must be /20 to /32: " + entry);
            }
            out.addAll(prefix >= 31 ? List.of(parts[0]) : hostsOf(addr, prefix));
            if (out.size() > MAX_HOSTS) {
                throw new IllegalArgumentException("more than " + MAX_HOSTS + " hosts");
            }
        }
        return new ArrayList<>(out);
    }

    /** All host addresses of the local IPv4 networks (deduplicated). */
    public static List<String> localHosts() {
        Set<String> out = new LinkedHashSet<>();
        try {
            Enumeration<NetworkInterface> ifs = NetworkInterface.getNetworkInterfaces();
            for (NetworkInterface ni : ifs == null ? List.<NetworkInterface> of() : Collections.list(ifs)) {
                if (!ni.isUp() || ni.isLoopback()) {
                    continue;
                }
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (!(a instanceof Inet4Address) || a.isLinkLocalAddress()) {
                        continue;
                    }
                    int prefix = ia.getNetworkPrefixLength();
                    out.addAll(hostsOf(a.getAddress(), prefix < MIN_LOCAL_PREFIX ? 24 : prefix));
                }
            }
        } catch (IOException e) {
            // no interfaces readable: nothing to scan
        }
        return new ArrayList<>(out);
    }

    static List<String> hostsOf(byte[] addr, int prefix) {
        List<String> hosts = new ArrayList<>();
        if (prefix < 1 || prefix > 30) {
            return hosts;
        }
        int ip = ((addr[0] & 0xFF) << 24) | ((addr[1] & 0xFF) << 16) | ((addr[2] & 0xFF) << 8) | (addr[3] & 0xFF);
        int mask = -1 << (32 - prefix);
        int net = ip & mask;
        int count = 1 << (32 - prefix);
        for (int i = 1; i < count - 1; i++) {
            int h = net + i;
            hosts.add(((h >>> 24) & 0xFF) + "." + ((h >>> 16) & 0xFF) + "." + ((h >>> 8) & 0xFF) + "." + (h & 0xFF));
        }
        return hosts;
    }

    static byte @Nullable [] parseIPv4(String s) {
        String[] p = s.trim().split("\\.");
        if (p.length != 4) {
            return null;
        }
        byte[] b = new byte[4];
        for (int i = 0; i < 4; i++) {
            try {
                int v = Integer.parseInt(p[i]);
                if (v < 0 || v > 255) {
                    return null;
                }
                b[i] = (byte) v;
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return b;
    }
}
