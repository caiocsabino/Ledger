package ledger;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Minimal strict JSON parser (RFC 8259). Integers -> Long (or BigInteger when out of range), fractions -> Double. */
public final class Json {
    private final String s;
    private int p;
    private static final int MAX_DEPTH = 100;

    private Json(String s) { this.s = s; }

    public static Object parse(String text) {
        Json j = new Json(text);
        j.ws();
        Object v = j.value(0);
        j.ws();
        if (j.p != text.length()) throw new JsonError("trailing data");
        return v;
    }

    private JsonError err(String m) { return new JsonError(m + " at " + p); }
    private void ws() { while (p < s.length() && " \t\r\n".indexOf(s.charAt(p)) >= 0) p++; }

    private Object value(int depth) {
        if (depth > MAX_DEPTH) throw err("too deep");
        if (p >= s.length()) throw err("eof");
        char c = s.charAt(p);
        if (c == '{') {
            p++; Map<String, Object> m = new LinkedHashMap<>(); ws();
            if (p < s.length() && s.charAt(p) == '}') { p++; return m; }
            while (true) {
                ws(); if (p >= s.length() || s.charAt(p) != '"') throw err("key expected");
                String k = str(); ws();
                if (p >= s.length() || s.charAt(p) != ':') throw err("':' expected");
                p++; ws();
                m.put(k, value(depth + 1)); ws();
                if (p >= s.length()) throw err("eof");
                char d = s.charAt(p++);
                if (d == '}') return m;
                if (d != ',') throw err("',' expected");
            }
        }
        if (c == '[') {
            p++; List<Object> l = new ArrayList<>(); ws();
            if (p < s.length() && s.charAt(p) == ']') { p++; return l; }
            while (true) {
                ws(); l.add(value(depth + 1)); ws();
                if (p >= s.length()) throw err("eof");
                char d = s.charAt(p++);
                if (d == ']') return l;
                if (d != ',') throw err("',' expected");
            }
        }
        if (c == '"') return str();
        if (s.startsWith("true", p)) { p += 4; return Boolean.TRUE; }
        if (s.startsWith("false", p)) { p += 5; return Boolean.FALSE; }
        if (s.startsWith("null", p)) { p += 4; return null; }
        return number();
    }

    private Object number() {
        int st = p;
        if (p < s.length() && s.charAt(p) == '-') p++;
        if (p >= s.length()) throw err("bad number");
        if (s.charAt(p) == '0') p++;
        else if (s.charAt(p) >= '1' && s.charAt(p) <= '9') while (p < s.length() && Character.isDigit(s.charAt(p))) p++;
        else throw err("bad number");
        boolean frac = false;
        if (p < s.length() && s.charAt(p) == '.') {
            frac = true; p++; int d = p;
            while (p < s.length() && Character.isDigit(s.charAt(p))) p++;
            if (p == d) throw err("bad number");
        }
        if (p < s.length() && (s.charAt(p) == 'e' || s.charAt(p) == 'E')) {
            frac = true; p++;
            if (p < s.length() && (s.charAt(p) == '+' || s.charAt(p) == '-')) p++;
            int d = p;
            while (p < s.length() && Character.isDigit(s.charAt(p))) p++;
            if (p == d) throw err("bad number");
        }
        String t = s.substring(st, p);
        if (frac) return Double.valueOf(t);
        BigInteger b = new BigInteger(t);
        return b.bitLength() < 64 ? (Object) b.longValue() : b;
    }

    private String str() {
        p++; StringBuilder b = new StringBuilder();
        while (true) {
            if (p >= s.length()) throw err("unterminated string");
            char c = s.charAt(p++);
            if (c == '"') return b.toString();
            if (c < 0x20) throw err("control char in string");
            if (c != '\\') { b.append(c); continue; }
            if (p >= s.length()) throw err("bad escape");
            char e = s.charAt(p++);
            switch (e) {
                case '"': b.append('"'); break; case '\\': b.append('\\'); break; case '/': b.append('/'); break;
                case 'b': b.append('\b'); break; case 'f': b.append('\f'); break; case 'n': b.append('\n'); break;
                case 'r': b.append('\r'); break; case 't': b.append('\t'); break;
                case 'u':
                    if (p + 4 > s.length()) throw err("bad escape");
                    try { b.append((char) Integer.parseInt(s.substring(p, p + 4), 16)); } catch (NumberFormatException x) { throw err("bad escape"); }
                    p += 4; break;
                default: throw err("bad escape");
            }
        }
    }
}
