#ifndef LEDGER_JSON_H
#define LEDGER_JSON_H

// JSON support for the ledger, built on cpp2json (externals/cpp2json, a git submodule).
//
//  * Models and commands list their fields with CPP2JSON_FIELDS / CPP2JSON_BASES and add
//    LEDGER_JSON_METHODS() so the ledger can serialise them through a base pointer.
//  * LoadStrict() reads untrusted text: every declared field must be present, unknown keys are
//    rejected and numbers are range checked. It never asserts.
//  * ParseJsonSafe() and the Read* helpers are for hand-written protocol messages: integers must be
//    JSON integers (1.0 is not an int), nesting is bounded and the root must be an object.

#include "cpp2json.h"
#include "ledger/DeterministicFixed.h"
#include "ledger/DeterministicRandom.h"

#include <cstdint>
#include <string>

namespace ledger
{
    using Json = cpp2json::Json;

    // Max string length accepted for any string field coming from the network.
    static const size_t kMaxStringField = 1 << 20;

    // Strict in-place load. On failure returns false, fills error and `out` may be partly updated,
    // so load into a fresh object and discard it on failure.
    template <class T>
    bool LoadStrict(const std::string& text, T& out, std::string* error = nullptr)
    {
        cpp2json::Options options;
        options.strictMissing = true;
        options.strictUnknown = true;
        try
        {
            cpp2json::from_json(text, out, options);
            return true;
        }
        catch (const std::exception& e)
        {
            if (error) *error = e.what();
            return false;
        }
    }

    // Rejects empty input, embedded NULs, nesting deeper than maxDepth and non-object roots.
    bool ParseJsonSafe(const std::string& text, Json& doc, std::string& error, int maxDepth = 16);

    // Typed member access. Each returns false when the member is missing or has the wrong type/range.
    bool ReadString(const Json& obj, const char* name, std::string& out, size_t maxLen = kMaxStringField);
    bool ReadInt32(const Json& obj, const char* name, int32_t& out);
    bool ReadUint32(const Json& obj, const char* name, uint32_t& out);
    bool ReadInt64(const Json& obj, const char* name, int64_t& out);
    bool ReadUint64(const Json& obj, const char* name, uint64_t& out);
    bool ReadBool(const Json& obj, const char* name, bool& out);

    // Same checks on a value (not a member).
    bool AsInt32(const Json& v, int32_t& out);
    bool AsInt64(const Json& v, int64_t& out);
    bool AsUint64(const Json& v, uint64_t& out);

    // Small builders for protocol replies.
    inline Json Str(const std::string& s) { return Json::string(s); }
    inline Json Int(int64_t v) { return Json::integer(v); }
    inline Json Uint(uint64_t v) { return Json::unsignedInteger(v); }
    inline Json Bool(bool v) { return Json::boolean(v); }
    inline std::string Dump(const Json& j) { return cpp2json::dump(j); }
}

// Every concrete model / command adds this inside its class body (next to CPP2JSON_FIELDS / CPP2JSON_BASES)
// so the ledger can serialise it through a LedgerModel* / LedgerCommand*.
#define LEDGER_JSON_METHODS() \
    std::string ToJson() const override { return ::cpp2json::to_json(*this); }

// det::Fixed is stored as its raw Q32.32 integer: exact, and identical on every platform.
namespace cpp2json
{
    template <>
    struct Adapter<det::Fixed>
    {
        static Json to_json(const det::Fixed& f) { return Json::integer(f.Raw()); }
        static void from_json(const Json& j, det::Fixed& f)
        {
            if (!std::holds_alternative<std::int64_t>(j.v)) throw Error(std::string("det::Fixed: expected integer, got ") + j.typeName());
            f = det::Fixed::FromRaw(std::get<std::int64_t>(j.v));
        }
    };

    // det::Random is stored as {"seed","drawn","reseedEvery"}; loading replays the draws (at most reseedEvery).
    template <>
    struct Adapter<det::Random>
    {
        static Json to_json(const det::Random& r)
        {
            return Json::object({ { "seed", Json::unsignedInteger(r.GetSeed()) },
                                  { "drawn", Json::unsignedInteger(r.GetDrawn()) },
                                  { "reseedEvery", Json::unsignedInteger(r.GetReseedEvery()) } });
        }
        static void from_json(const Json& j, det::Random& r)
        {
            uint64_t seed, drawn, every;
            if (!j.isObject() || !ledger::ReadUint64(j, "seed", seed) || !ledger::ReadUint64(j, "drawn", drawn) ||
                !ledger::ReadUint64(j, "reseedEvery", every) || seed > 0xFFFFFFFFull || drawn > 0xFFFFFFFFull || every > 0xFFFFFFFFull)
                throw Error("det::Random: expected {seed, drawn, reseedEvery} as 32-bit unsigned integers");
            if (!r.Restore(static_cast<uint32_t>(seed), static_cast<uint32_t>(drawn), static_cast<uint32_t>(every)))
                throw Error("det::Random: drawn must be smaller than reseedEvery");
        }
    };
}

#endif
