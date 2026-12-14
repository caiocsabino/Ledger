package sync;

import java.nio.charset.StandardCharsets;

public final class Hash {
    private Hash() {}
    /** FNV-1a 64 over the UTF-8 bytes, lowercase hex (identical in every port). */
    public static String fnv(String text) {
        long h = 0xcbf29ce484222325L;
        for (byte b : text.getBytes(StandardCharsets.UTF_8)) { h ^= (b & 0xff); h *= 0x100000001b3L; }
        return String.format("%016x", h);
    }
}
