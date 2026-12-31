"""Helpers used by code generated from LRL (deterministic integer semantics + strict JSON reading)."""


def idiv(a, b):
    """Integer division truncating toward zero (C / Java semantics). Raises ZeroDivisionError."""
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def imod(a, b):
    return a - b * idiv(a, b)


def ix(i):
    """List index: negative indexes are errors (Python would silently wrap; C++ .at() and Java get() throw)."""
    if i < 0:
        raise IndexError("negative index")
    return i


_ESC = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def json_str(s):
    """Same escaping as lrl::jsonStr in ledger/cpp/include/ledger/LrlRuntime.h (and the Java port)."""
    out = ['"']
    for ch in s:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ord(ch) < 0x20:
            out.append("\\u%04X" % ord(ch))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


class JsonError(Exception):
    pass


def _int(v, lo, hi, what):
    if type(v) is not int or v < lo or v > hi:
        raise JsonError("bad %s" % what)
    return v


def to_int(v):
    return _int(v, -2147483648, 2147483647, "int")


def to_long(v):
    return _int(v, -9223372036854775808, 9223372036854775807, "long")


def to_bool(v):
    if type(v) is not bool:
        raise JsonError("bad bool")
    return v


def to_str(v):
    if type(v) is not str or len(v) > 1 << 20:
        raise JsonError("bad string")
    return v


def to_uint32(v):
    return _int(v, 0, 4294967295, "id")


def read_command_header(d):
    """(model id, timestamp, sequence) of a command JSON."""
    model_id, timestamp, sequence = to_uint32(req(d, "m_modelID")), to_long(req(d, "m_timestamp")), to_long(req(d, "m_sequenceNumber"))
    if timestamp < 0 or sequence < -1:
        raise JsonError("bad command header")
    return model_id, timestamp, sequence


def only_keys(d, keys):
    """Strict loading: a key that is not one of `keys` rejects the JSON (a field the rules do not know is not ignored)."""
    if type(d) is not dict:
        raise JsonError("expected object")
    for key in d:
        if key not in keys:
            raise JsonError("unknown field %s" % key)


def req(d, key):
    if type(d) is not dict or key not in d:
        raise JsonError("missing %s" % key)
    return d[key]


def to_list(v):
    if type(v) is not list or len(v) > 1 << 20:
        raise JsonError("bad list")
    return v
