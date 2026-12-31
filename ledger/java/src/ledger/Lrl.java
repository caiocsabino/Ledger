package ledger;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Runtime helpers for generated code: strict JSON field access and canonical string escaping. */
public final class Lrl {
    private Lrl() {}

    public static String jsonStr(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\b': b.append("\\b"); break;
                case '\f': b.append("\\f"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                default:
                    if (c < 0x20) b.append(String.format("\\u%04X", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }

    @SuppressWarnings("unchecked")
    public static Map<String, Object> obj(Object o) {
        if (!(o instanceof Map)) throw new JsonError("expected object");
        return (Map<String, Object>) o;
    }

    /** Strict loading: a key that is not one of `keys` rejects the JSON (a field the rules do not know is not ignored). */
    public static void onlyKeys(Map<String, Object> d, String... keys) {
        for (String k : d.keySet()) {
            boolean known = false;
            for (String key : keys) known = known || key.equals(k);
            if (!known) throw new JsonError("unknown field " + k);
        }
    }

    public static Object req(Map<String, Object> d, String k) {
        if (!d.containsKey(k)) throw new JsonError("missing field " + k);
        return d.get(k);
    }

    private static long num(Object v, long lo, long hi, String what) {
        long x;
        if (v instanceof Long) x = (Long) v;
        else throw new JsonError("bad " + what);
        if (x < lo || x > hi) throw new JsonError("bad " + what);
        return x;
    }

    public static long toUint32(Object v) { return num(v, 0, 4294967295L, "id"); }
    public static int toInt(Object v) { return (int) num(v, Integer.MIN_VALUE, Integer.MAX_VALUE, "int"); }
    public static long toLong(Object v) { return num(v, Long.MIN_VALUE, Long.MAX_VALUE, "long"); }
    public static boolean toBool(Object v) { if (!(v instanceof Boolean)) throw new JsonError("bad bool"); return (Boolean) v; }
    public static String toStr(Object v) {
        if (!(v instanceof String) || ((String) v).length() > (1 << 20)) throw new JsonError("bad string");
        return (String) v;
    }
    @SuppressWarnings("unchecked")
    public static List<Object> toList(Object v) { if (!(v instanceof List)) throw new JsonError("bad list"); return (List<Object>) v; }

    public static <T> ArrayList<T> fill(int n, T v) {
        if (n < 0) throw new IllegalArgumentException("negative size");
        ArrayList<T> r = new ArrayList<>(n);
        for (int i = 0; i < n; i++) r.add(v);
        return r;
    }

    public static <T> String listJson(List<T> l, java.util.function.Function<T, String> f) {
        StringBuilder b = new StringBuilder("[");
        for (int i = 0; i < l.size(); i++) { if (i > 0) b.append(','); b.append(f.apply(l.get(i))); }
        return b.append(']').toString();
    }

    public static <T> ArrayList<T> mapList(List<Object> l, java.util.function.Function<Object, T> f) {
        ArrayList<T> r = new ArrayList<>(l.size());
        for (Object o : l) r.add(f.apply(o));
        return r;
    }

    public interface Copyable<T> { T copy(); }

    @SuppressWarnings("unchecked")
    public static <T> ArrayList<T> copyList(List<T> l) {
        ArrayList<T> r = new ArrayList<>(l.size());
        for (T x : l) r.add(x instanceof Copyable ? (T) ((Copyable<?>) x).copy() : x);
        return r;
    }
}
