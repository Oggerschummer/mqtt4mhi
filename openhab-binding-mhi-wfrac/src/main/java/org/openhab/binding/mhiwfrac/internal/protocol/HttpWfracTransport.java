/*
 * mhi-wfrac openHAB binding. Ported from mqtt4mhi (wfrac.py 2.1.2).
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.cert.X509Certificate;
import java.util.Locale;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLEngine;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509ExtendedTrustManager;

import org.eclipse.jdt.annotation.NonNullByDefault;
import org.eclipse.jdt.annotation.Nullable;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/**
 * HTTPS (fallback HTTP) transport: POST {@code <proto>://<ip>:<port>/beaver/command/<cmd>}.
 *
 * The module uses a self-signed certificate on a bare IP address. Certificate and host name checks
 * are therefore skipped for these connections only (own SSL context, not the JVM default).
 * Requests are serialised and spaced by at least 1 s, as the module handles one request at a time.
 */
@NonNullByDefault
public class HttpWfracTransport implements WfracTransport {
    private static final long MIN_SPACING_MS = 1000;
    private static final int MAX_RESPONSE_BYTES = 256 * 1024;

    private final Logger logger = LoggerFactory.getLogger(HttpWfracTransport.class);
    private final String host;
    private final int port;
    private final Object lock = new Object();
    private volatile @Nullable String protocol; // learned: "https" or "http"
    private long nextRequestAt;

    private static volatile @Nullable SSLSocketFactory sslFactory;

    public HttpWfracTransport(String host, int port) {
        this.host = host;
        this.port = port;
    }

    @Override
    public JsonObject post(String command, JsonObject body, int timeoutMs) throws IOException {
        synchronized (lock) {
            long wait = nextRequestAt - System.currentTimeMillis();
            if (wait > 0) {
                try {
                    Thread.sleep(wait);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException("interrupted");
                }
            }
            try {
                return postOnce(command, body, timeoutMs);
            } finally {
                nextRequestAt = Math.max(nextRequestAt, System.currentTimeMillis() + MIN_SPACING_MS);
            }
        }
    }

    private JsonObject postOnce(String command, JsonObject body, int timeoutMs) throws IOException {
        String learned = protocol;
        String[] order = learned != null ? new String[] { learned } : new String[] { "https", "http" };
        IOException last = null;
        for (String proto : order) {
            String url = proto + "://" + host + ":" + port + "/beaver/command/" + command;
            try {
                JsonObject result = request(url, body, timeoutMs);
                protocol = proto;
                return result;
            } catch (IOException | RuntimeException e) {
                logger.debug("{} {} failed: {}", proto.toUpperCase(Locale.ROOT), command, e.toString());
                last = e instanceof IOException io ? io : new IOException(e.getMessage(), e);
            }
        }
        throw last != null ? last : new IOException("no protocol tried");
    }

    private JsonObject request(String url, JsonObject body, int timeoutMs) throws IOException {
        logger.trace("POST {} body={}", url, body);
        HttpURLConnection conn = (HttpURLConnection) URI.create(url).toURL().openConnection();
        try {
            if (conn instanceof HttpsURLConnection https) {
                https.setSSLSocketFactory(sslFactory());
                https.setHostnameVerifier((h, s) -> true);
            }
            conn.setRequestMethod("POST");
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(timeoutMs);
            conn.setReadTimeout(timeoutMs);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("Connection", "close");
            byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(payload.length);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(payload);
            }
            int status = conn.getResponseCode();
            if (status < 200 || status >= 300) {
                throw new IOException("HTTP " + status);
            }
            String text;
            try (InputStream is = conn.getInputStream()) {
                text = readLimited(is);
            }
            logger.trace("Response from {}: {}", url, text.length() > 500 ? text.substring(0, 500) : text);
            return JsonParser.parseString(text).getAsJsonObject();
        } finally {
            conn.disconnect();
        }
    }

    private static String readLimited(InputStream is) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = is.read(buf)) > 0) {
            bos.write(buf, 0, n);
            if (bos.size() > MAX_RESPONSE_BYTES) {
                throw new IOException("response too large");
            }
        }
        return bos.toString(StandardCharsets.UTF_8);
    }

    private static SSLSocketFactory sslFactory() throws IOException {
        SSLSocketFactory f = sslFactory;
        if (f == null) {
            try {
                SSLContext ctx = SSLContext.getInstance("TLS");
                ctx.init(null, new TrustManager[] { new TrustAllManager() }, null);
                f = ctx.getSocketFactory();
                sslFactory = f;
            } catch (GeneralSecurityException e) {
                throw new IOException("TLS setup failed: " + e.getMessage(), e);
            }
        }
        return f;
    }

    /** Accepts the module's self-signed certificate. Used only for connections of this transport. */
    @NonNullByDefault({}) // implements an interface without null annotations
    private static final class TrustAllManager extends X509ExtendedTrustManager {
        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType) {
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType) {
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType, Socket socket) {
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType, Socket socket) {
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType, SSLEngine engine) {
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType, SSLEngine engine) {
        }

        @Override
        public X509Certificate[] getAcceptedIssuers() {
            return new X509Certificate[0];
        }
    }
}
