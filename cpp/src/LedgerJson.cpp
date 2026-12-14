#include "ledger/LedgerJson.h"

#include <cstring>
#include <limits>

namespace ledger
{
    bool ParseJsonSafe(const std::string& text, Json& doc, std::string& error, int maxDepth)
    {
        if (text.empty()) { error = "empty body"; return false; }
        if (std::strlen(text.c_str()) != text.size()) { error = "embedded NUL"; return false; }

        int depth = 0;
        bool inString = false, escape = false;
        for (char c : text)
        {
            if (inString)
            {
                if (escape) escape = false;
                else if (c == '\\') escape = true;
                else if (c == '"') inString = false;
                continue;
            }
            if (c == '"') inString = true;
            else if (c == '{' || c == '[') { if (++depth > maxDepth) { error = "json nesting too deep"; return false; } }
            else if (c == '}' || c == ']') { depth--; }
        }

        try
        {
            doc = cpp2json::parse(text);
        }
        catch (const std::exception&)
        {
            error = "json parse error";
            return false;
        }
        if (!doc.isObject()) { error = "root is not an object"; return false; }
        return true;
    }

    bool AsInt64(const Json& v, int64_t& out)
    {
        if (!std::holds_alternative<std::int64_t>(v.v)) return false; // uint64 here means > INT64_MAX
        out = std::get<std::int64_t>(v.v);
        return true;
    }

    bool AsUint64(const Json& v, uint64_t& out)
    {
        if (const std::int64_t* i = std::get_if<std::int64_t>(&v.v))
        {
            if (*i < 0) return false;
            out = static_cast<uint64_t>(*i);
            return true;
        }
        if (const std::uint64_t* u = std::get_if<std::uint64_t>(&v.v)) { out = *u; return true; }
        return false;
    }

    bool AsInt32(const Json& v, int32_t& out)
    {
        int64_t x;
        if (!AsInt64(v, x) || x < std::numeric_limits<int32_t>::min() || x > std::numeric_limits<int32_t>::max()) return false;
        out = static_cast<int32_t>(x);
        return true;
    }

    bool ReadString(const Json& obj, const char* name, std::string& out, size_t maxLen)
    {
        const Json* v = obj.find(name);
        if (!v || !v->isString() || v->asString().size() > maxLen) return false;
        out = v->asString();
        return true;
    }

    bool ReadInt32(const Json& obj, const char* name, int32_t& out)
    {
        const Json* v = obj.find(name);
        return v && AsInt32(*v, out);
    }

    bool ReadUint32(const Json& obj, const char* name, uint32_t& out)
    {
        const Json* v = obj.find(name);
        uint64_t x;
        if (!v || !AsUint64(*v, x) || x > std::numeric_limits<uint32_t>::max()) return false;
        out = static_cast<uint32_t>(x);
        return true;
    }

    bool ReadInt64(const Json& obj, const char* name, int64_t& out)
    {
        const Json* v = obj.find(name);
        return v && AsInt64(*v, out);
    }

    bool ReadUint64(const Json& obj, const char* name, uint64_t& out)
    {
        const Json* v = obj.find(name);
        return v && AsUint64(*v, out);
    }

    bool ReadBool(const Json& obj, const char* name, bool& out)
    {
        const Json* v = obj.find(name);
        if (!v || !v->isBool()) return false;
        out = std::get<bool>(v->v);
        return true;
    }
}
