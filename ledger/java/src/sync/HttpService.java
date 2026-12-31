package sync;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import ledger.Lrl;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.URL;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.ByteBuffer;
import java.util.concurrent.Executors;

/** HTTP glue (JDK built-in server) around the transport-independent sync.Server. */
public final class HttpService {
    public static HttpServer start(Server server, int port) throws IOException {
        HttpServer http = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 64);
        http.createContext("/", (HttpExchange ex) -> {
            Server.Response r;
            try {
                String body = "";
                if (ex.getRequestMethod().equals("POST")) {
                    byte[] raw = readLimited(ex.getRequestBody(), server.policy.maxBody);
                    if (raw == null) {
                        r = new Server.Response(413, "{\"ok\":false,\"error\":\"body too large\"}");
                        reply(ex, r); return;
                    }
                    try {
                        body = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(raw)).toString();
                    } catch (CharacterCodingException e) {
                        reply(ex, new Server.Response(400, "{\"ok\":false,\"error\":\"bad utf-8\"}")); return;
                    }
                }
                String path = ex.getRequestURI().getRawPath() + (ex.getRequestURI().getRawQuery() == null ? "" : "?" + ex.getRequestURI().getRawQuery());
                r = server.handle(ex.getRequestMethod(), path, body);
            } catch (RuntimeException e) {
                r = new Server.Response(500, "{\"ok\":false,\"error\":" + Lrl.jsonStr("internal error: " + e) + "}");
            }
            reply(ex, r);
        });
        http.setExecutor(Executors.newFixedThreadPool(8));
        http.start();
        return http;
    }

    private static byte[] readLimited(InputStream in, int max) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[8192]; int n;
        while ((n = in.read(buf)) > 0) { b.write(buf, 0, n); if (b.size() > max) return null; }
        return b.toByteArray();
    }

    private static void reply(HttpExchange ex, Server.Response r) throws IOException {
        byte[] data = r.body.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().set("Content-Type", "application/json");
        ex.sendResponseHeaders(r.status, data.length);
        try (OutputStream o = ex.getResponseBody()) { o.write(data); }
    }

    public static sync.ClientLedger.Transport transport(String host, int port) {
        return (method, path, body) -> {
            try {
                HttpURLConnection c = (HttpURLConnection) new URL("http://" + host + ":" + port + path).openConnection();
                c.setRequestMethod(method);
                c.setConnectTimeout(10000); c.setReadTimeout(10000);
                if (!body.isEmpty()) {
                    c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/json");
                    try (OutputStream o = c.getOutputStream()) { o.write(body.getBytes(StandardCharsets.UTF_8)); }
                }
                int st = c.getResponseCode();
                InputStream in = st >= 400 ? c.getErrorStream() : c.getInputStream();
                String text = in == null ? "" : new String(in.readAllBytes(), StandardCharsets.UTF_8);
                return new Server.Response(st, text);
            } catch (IOException e) { throw new IllegalStateException("transport: " + e); }
        };
    }
}
