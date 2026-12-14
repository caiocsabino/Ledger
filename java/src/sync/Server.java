package sync;

import ledger.*;
import java.util.*;

/** Transport-independent request handler (same routes as the Python and C++ servers). */
public final class Server {
    public static final class Response {
        public final int status; public final String body;
        public Response(int s, String b) { status = s; body = b; }
    }

    private final Game game;
    public final Policy policy;
    private final Map<Long, ServerSession> sessions = new HashMap<>();

    public Server(Game game, Policy policy) { this.game = game; this.policy = policy; }

    static Response err(int code, String msg) { return new Response(code, "{\"ok\":false,\"error\":" + Lrl.jsonStr(msg) + "}"); }

    private static String stateBody(ServerSession s) {
        return "{\"ok\":true,\"seq\":" + s.seq() + ",\"hash\":\"" + s.hash() + "\",\"state\":" + s.stateJson() + "}";
    }

    private synchronized ServerSession session(long id) { return sessions.get(id); }

    public Response handle(String method, String path, String bodyText) {
        int q = path.indexOf('?');
        String route = q < 0 ? path : path.substring(0, q), query = q < 0 ? "" : path.substring(q + 1);
        try {
            if (route.equals("/health") && method.equals("GET")) return new Response(200, "{\"ok\":true}");
            if (method.equals("POST") && bodyText.length() > policy.maxBody) return err(413, "body too large");
            if (route.equals("/new") && method.equals("POST")) {
                Map<String, Object> b = Lrl.obj(Json.parse(bodyText));
                Object mid = b.get("modelId"), ts = b.get("timestamp");
                if (!(mid instanceof Long) || !(ts instanceof Long) || (Long) mid < 0 || (Long) mid > 4294967295L
                    || (Long) ts < 0 || (Long) ts > policy.maxTimestamp) return err(400, "bad modelId/timestamp");
                synchronized (this) {
                    if (sessions.containsKey(mid)) return err(409, "model exists");
                    ServerSession s = new ServerSession(game, (Long) mid, (Long) ts, policy);
                    sessions.put((Long) mid, s);
                    return new Response(200, stateBody(s));
                }
            }
            if (route.equals("/state") && method.equals("GET")) {
                ServerSession s = null;
                for (String part : query.split("&")) {
                    int e = part.indexOf('=');
                    if (e > 0 && part.substring(0, e).equals("model") && part.substring(e + 1).matches("[0-9]{1,18}"))
                        s = session(Long.parseLong(part.substring(e + 1)));
                }
                if (s == null) return err(404, "no such model");
                synchronized (s) { return new Response(200, stateBody(s)); }
            }
            if (route.equals("/sync") && method.equals("POST")) {
                Map<String, Object> b = Lrl.obj(Json.parse(bodyText));
                Object mid = b.get("modelId");
                ServerSession s = mid instanceof Long ? session((Long) mid) : null;
                if (s == null) return err(404, "no such model");
                try { return new Response(200, s.sync(b)); } catch (IllegalArgumentException e) { return err(400, e.getMessage()); }
            }
            return err(404, "unknown route");
        } catch (JsonError e) {
            return err(400, "bad request");
        }
    }
}
