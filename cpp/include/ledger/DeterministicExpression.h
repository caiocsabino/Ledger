#ifndef DETERMINISTIC_EXPRESSION_H
#define DETERMINISTIC_EXPRESSION_H

// Tiny arithmetic expression evaluator on det::Fixed (replaces floating point expression
// parsers for gameplay data such as prize formulas). Every platform gets identical results.
//
// Grammar:  expr   := term (('+'|'-') term)*
//           term   := unary (('*'|'/') unary)*
//           unary  := '-' unary | primary
//           primary:= number | variable | func '(' expr (',' expr)* ')' | '(' expr ')'
// Numbers are decimal literals ("10", "0.25"), converted with integer math.
// Functions: sqrt, floor, abs, min, max, log2.
// Variables: [A-Za-z_][A-Za-z0-9_]* looked up in the supplied map. Unknown names are an error.
// Nesting depth and input length are limited; any problem makes Evaluate return false.

#include "ledger/DeterministicFixed.h"
#include <map>
#include <string>
#include <vector>

namespace det
{
    class Expression
    {
    public:
        typedef std::map<std::string, Fixed> Variables;

        static bool Evaluate(const std::string& text, const Variables& variables, Fixed& result)
        {
            if (text.size() > 256) return false;
            Expression e(text, variables);
            Fixed value;
            if (!e.parseExpr(value, 0)) return false;
            e.skipSpaces();
            if (e.m_pos != text.size()) return false;
            result = value;
            return true;
        }

    private:
        Expression(const std::string& t, const Variables& v) : m_text(t), m_vars(v), m_pos(0) {}

        static const int kMaxDepth = 32;

        void skipSpaces() { while (m_pos < m_text.size() && (m_text[m_pos] == ' ' || m_text[m_pos] == '\t')) ++m_pos; }
        bool accept(char c) { skipSpaces(); if (m_pos < m_text.size() && m_text[m_pos] == c) { ++m_pos; return true; } return false; }
        static bool isDigit(char c) { return c >= '0' && c <= '9'; }
        static bool isAlpha(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'; }

        bool parseExpr(Fixed& out, int depth)
        {
            if (depth > kMaxDepth) return false;
            if (!parseTerm(out, depth + 1)) return false;
            for (;;)
            {
                Fixed rhs;
                if (accept('+')) { if (!parseTerm(rhs, depth + 1)) return false; out = out + rhs; }
                else if (accept('-')) { if (!parseTerm(rhs, depth + 1)) return false; out = out - rhs; }
                else return true;
            }
        }

        bool parseTerm(Fixed& out, int depth)
        {
            if (depth > kMaxDepth) return false;
            if (!parseUnary(out, depth + 1)) return false;
            for (;;)
            {
                Fixed rhs;
                if (accept('*')) { if (!parseUnary(rhs, depth + 1)) return false; out = out * rhs; }
                else if (accept('/')) { if (!parseUnary(rhs, depth + 1)) return false; out = out / rhs; }
                else return true;
            }
        }

        bool parseUnary(Fixed& out, int depth)
        {
            if (depth > kMaxDepth) return false;
            if (accept('-')) { Fixed v; if (!parseUnary(v, depth + 1)) return false; out = Fixed() - v; return true; }
            return parsePrimary(out, depth + 1);
        }

        bool parseNumber(Fixed& out)
        {
            int64_t whole = 0;
            size_t digits = 0;
            while (m_pos < m_text.size() && isDigit(m_text[m_pos]))
            {
                if (whole > (INT64_MAX - 9) / 10) return false;
                whole = whole * 10 + (m_text[m_pos++] - '0');
                ++digits;
            }
            if (digits == 0) return false;
            out = Fixed::FromInt(whole);
            if (m_pos < m_text.size() && m_text[m_pos] == '.')
            {
                ++m_pos;
                int64_t frac = 0, scale = 1;
                size_t fd = 0;
                while (m_pos < m_text.size() && isDigit(m_text[m_pos]))
                {
                    if (fd < 9) { frac = frac * 10 + (m_text[m_pos] - '0'); scale *= 10; ++fd; } // extra digits ignored
                    ++m_pos;
                }
                if (fd == 0) return false;
                out = out + Fixed::FromRatio(frac, scale);
            }
            return true;
        }

        bool parsePrimary(Fixed& out, int depth)
        {
            if (depth > kMaxDepth) return false;
            skipSpaces();
            if (m_pos >= m_text.size()) return false;

            if (accept('(')) { if (!parseExpr(out, depth + 1)) return false; return accept(')'); }
            if (isDigit(m_text[m_pos])) return parseNumber(out);

            if (isAlpha(m_text[m_pos]))
            {
                size_t start = m_pos;
                while (m_pos < m_text.size() && (isAlpha(m_text[m_pos]) || isDigit(m_text[m_pos]))) ++m_pos;
                const std::string name = m_text.substr(start, m_pos - start);

                if (accept('('))
                {
                    std::vector<Fixed> args;
                    if (!accept(')'))
                    {
                        do { Fixed a; if (!parseExpr(a, depth + 1)) return false; args.push_back(a); if (args.size() > 8) return false; } while (accept(','));
                        if (!accept(')')) return false;
                    }
                    if (name == "sqrt" && args.size() == 1) { out = Fixed::Sqrt(args[0]); return true; }
                    if (name == "log2" && args.size() == 1) { out = Fixed::Log2(args[0]); return true; }
                    if (name == "floor" && args.size() == 1) { out = Fixed::FromInt(args[0].Floor()); return true; }
                    if (name == "abs" && args.size() == 1) { out = args[0] < Fixed() ? Fixed() - args[0] : args[0]; return true; }
                    if (name == "min" && args.size() == 2) { out = args[0] < args[1] ? args[0] : args[1]; return true; }
                    if (name == "max" && args.size() == 2) { out = args[0] > args[1] ? args[0] : args[1]; return true; }
                    return false;
                }

                Variables::const_iterator it = m_vars.find(name);
                if (it == m_vars.end()) return false;
                out = it->second;
                return true;
            }
            return false;
        }

        const std::string& m_text;
        const Variables& m_vars;
        size_t m_pos;
    };
}

#endif
