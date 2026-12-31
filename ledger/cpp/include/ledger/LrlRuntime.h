#pragma once
// Runtime support for C++ code generated from LRL (integer semantics, strict JSON reading, small interfaces).
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include <type_traits>
#include "ledger/LedgerJson.h"   // cpp2json

namespace lrl {

struct JsonError : std::runtime_error { explicit JsonError(const std::string& m) : std::runtime_error(m) {} };

// C-style truncating division with a checked divisor (Python/Java ports have the same semantics).
template <class A, class B> inline typename std::common_type<A, B>::type idiv(A a, B b) {
    typedef typename std::common_type<A, B>::type T;
    if (b == 0) throw std::runtime_error("division by zero");
    if (b == -1) return (T)(0 - (T)a);
    return (T)a / (T)b;
}
template <class A, class B> inline typename std::common_type<A, B>::type imod(A a, B b) {
    typedef typename std::common_type<A, B>::type T;
    if (b == 0) throw std::runtime_error("division by zero");
    if (b == -1) return 0;
    return (T)a % (T)b;
}
template <class A, class B> inline typename std::common_type<A, B>::type min(A a, B b) { typedef typename std::common_type<A, B>::type T; return (T)a < (T)b ? (T)a : (T)b; }
template <class A, class B> inline typename std::common_type<A, B>::type max(A a, B b) { typedef typename std::common_type<A, B>::type T; return (T)a > (T)b ? (T)a : (T)b; }
template <class A> inline A abs(A a) { return a < 0 ? (A)(0 - a) : a; }

template <class T> inline std::vector<T> makeList(int32_t n, const T& v) {
    if (n < 0) throw std::runtime_error("negative list size");
    return std::vector<T>((size_t)n, v);
}
template <class T> inline T popBack(std::vector<T>& v) { if (v.empty()) throw std::out_of_range("popBack"); T x = v.back(); v.pop_back(); return x; }
inline std::string substring(const std::string& s, int32_t a, int32_t b) {
    if (a < 0 || b < a || (size_t)b > s.size()) throw std::out_of_range("substring");
    return s.substr((size_t)a, (size_t)(b - a));
}

// canonical string escaping (same as the Python and Java ports)
inline void jsonStr(std::string& out, const std::string& s) {
    out += '"';
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break; case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break; case '\f': out += "\\f"; break; case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break; case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) { char b[8]; snprintf(b, sizeof b, "\\u%04X", c); out += b; } else out += (char)c;
        }
    }
    out += '"';
}

// strict readers (never assert, never coerce)
using Json = ledger::Json;
inline const Json& req(const Json& d, const char* k) {
    const Json* v = d.find(k);
    if (!v) throw JsonError(std::string("missing field ") + k);
    return *v;
}
inline int32_t toInt(const Json& v) { int32_t x; if (!ledger::AsInt32(v, x)) throw JsonError("bad int"); return x; }
inline int64_t toLong(const Json& v) { int64_t x; if (!ledger::AsInt64(v, x)) throw JsonError("bad long"); return x; }
inline bool toBool(const Json& v) { if (!v.isBool()) throw JsonError("bad bool"); return std::get<bool>(v.v); }
inline std::string toStr(const Json& v) {
    if (!v.isString() || v.asString().size() > (1u << 20)) throw JsonError("bad string");
    return v.asString();
}
inline uint32_t toUint32(const Json& v) { int64_t x = toLong(v); if (x < 0 || x > 4294967295LL) throw JsonError("bad id"); return (uint32_t)x; }
inline const Json& obj(const Json& v) { if (!v.isObject()) throw JsonError("expected object"); return v; }
// strict loading: a key that is not one of `keys` rejects the JSON (a field the rules do not know is not ignored)
inline void onlyKeys(const Json& d, std::initializer_list<std::string_view> keys) {
    for (const auto& member : obj(d).asObject()) {
        bool known = false;
        for (std::string_view k : keys) known = known || member.first == k;
        if (!known) throw JsonError("unknown field " + member.first);
    }
}

// the headers every model and command JSON starts with
inline void readLedgerHeader(const Json& d, uint32_t& modelID, uint64_t& timestamp, uint64_t& total) {
    modelID = toUint32(req(obj(d), "m_modelID"));
    int64_t ts = toLong(req(d, "m_timestamp")), n = toLong(req(d, "m_totalCommandsExecuted"));
    if (ts < 0 || n < 0) throw JsonError("bad ledger header");
    timestamp = (uint64_t)ts; total = (uint64_t)n;
}
inline void readCommandHeader(const Json& d, uint32_t& modelID, uint64_t& timestamp, int64_t& sequence) {
    modelID = toUint32(req(obj(d), "m_modelID"));
    int64_t ts = toLong(req(d, "m_timestamp"));
    sequence = toLong(req(d, "m_sequenceNumber"));
    if (ts < 0 || sequence < -1) throw JsonError("bad command header");
    timestamp = (uint64_t)ts;
}
inline std::string commandHeaderJson(uint32_t modelID, uint64_t timestamp, int64_t sequence, const std::string& commandID) {
    std::string out = "{\"m_modelID\":" + std::to_string(modelID) + ",\"m_timestamp\":" + std::to_string(timestamp) +
                      ",\"m_sequenceNumber\":" + std::to_string(sequence) + ",\"m_commandID\":";
    jsonStr(out, commandID);
    return out;
}

template <class T, class F> inline std::vector<T> readList(const Json& v, F f) {
    if (!v.isArray()) throw JsonError("bad list");
    std::vector<T> r; r.reserve(v.asArray().size());
    for (const Json& x : v.asArray()) r.push_back(f(x));
    return r;
}

// generated notifications describe themselves the same way in C++, Java and Python
struct NotificationIface {
    virtual ~NotificationIface() {}
    virtual std::string describe() const = 0;
};

} // namespace lrl
