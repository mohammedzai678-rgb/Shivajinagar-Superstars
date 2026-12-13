#pragma once

// Minimal zero-dependency recursive-descent JSON parser for host C++17 tests
// Loads protocol/test_vectors/alert_engine_vectors.json (DATA_FORMATS.md §3)

#include <cctype>
#include <cstdlib>
#include <fstream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace minjson {

enum class Type { Null, Bool, Number, String, Array, Object };

struct Value {
    Type type = Type::Null;
    bool b_val = false;
    double n_val = 0.0;
    std::string s_val;
    std::vector<Value> arr;
    std::map<std::string, Value> obj;

    bool isNull() const   { return type == Type::Null; }
    bool isBool() const   { return type == Type::Bool; }
    bool isNumber() const { return type == Type::Number; }
    bool isString() const { return type == Type::String; }
    bool isArray() const  { return type == Type::Array; }
    bool isObject() const { return type == Type::Object; }

    bool has(const std::string& k) const {
        return type == Type::Object && obj.find(k) != obj.end();
    }

    const Value& at(const std::string& k) const {
        static const Value kNull{};
        if (type != Type::Object) return kNull;
        auto it = obj.find(k);
        return (it != obj.end()) ? it->second : kNull;
    }

    double asDouble(double def = 0.0) const {
        return (type == Type::Number) ? n_val : def;
    }

    int64_t asInt(int64_t def = 0) const {
        return (type == Type::Number) ? static_cast<int64_t>(n_val) : def;
    }

    bool asBool(bool def = false) const {
        return (type == Type::Bool) ? b_val : def;
    }

    std::string asString(const std::string& def = "") const {
        return (type == Type::String) ? s_val : def;
    }
};

class Parser {
public:
    explicit Parser(const std::string& src) : src_(src) {}

    Value parse() {
        skipWs();
        Value v = parseValue();
        skipWs();
        return v;
    }

private:
    const std::string& src_;
    size_t pos_ = 0;

    void skipWs() {
        while (pos_ < src_.size() && std::isspace(static_cast<unsigned char>(src_[pos_]))) {
            ++pos_;
        }
    }

    char peek() const { return (pos_ < src_.size()) ? src_[pos_] : '\0'; }
    char get() { return (pos_ < src_.size()) ? src_[pos_++] : '\0'; }

    Value parseValue() {
        skipWs();
        const char c = peek();
        if (c == '{') return parseObject();
        if (c == '[') return parseArray();
        if (c == '"') {
            Value v;
            v.type = Type::String;
            v.s_val = parseString();
            return v;
        }
        if (c == 't' || c == 'f') return parseBool();
        if (c == 'n') return parseNull();
        if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) return parseNumber();
        throw std::runtime_error("Unexpected character in JSON at pos " + std::to_string(pos_));
    }

    std::string parseString() {
        get();  // '"'
        std::string out;
        while (pos_ < src_.size()) {
            char c = get();
            if (c == '"') return out;
            if (c == '\\') {
                char e = get();
                switch (e) {
                    case '"':  out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/':  out.push_back('/'); break;
                    case 'b':  out.push_back('\b'); break;
                    case 'f':  out.push_back('\f'); break;
                    case 'n':  out.push_back('\n'); break;
                    case 'r':  out.push_back('\r'); break;
                    case 't':  out.push_back('\t'); break;
                    case 'u':  pos_ += 4; out.push_back('?'); break;
                    default:   out.push_back(e); break;
                }
            } else {
                out.push_back(c);
            }
        }
        throw std::runtime_error("Unterminated JSON string");
    }

    Value parseBool() {
        Value v;
        v.type = Type::Bool;
        if (src_.compare(pos_, 4, "true") == 0) {
            pos_ += 4;
            v.b_val = true;
            return v;
        }
        if (src_.compare(pos_, 5, "false") == 0) {
            pos_ += 5;
            v.b_val = false;
            return v;
        }
        throw std::runtime_error("Invalid boolean literal");
    }

    Value parseNull() {
        if (src_.compare(pos_, 4, "null") == 0) {
            pos_ += 4;
            return Value{};
        }
        throw std::runtime_error("Invalid null literal");
    }

    Value parseNumber() {
        const char* start = src_.c_str() + pos_;
        char* end = nullptr;
        const double val = std::strtod(start, &end);
        if (end == start) throw std::runtime_error("Invalid JSON number");
        pos_ = static_cast<size_t>(end - src_.c_str());
        Value v;
        v.type = Type::Number;
        v.n_val = val;
        return v;
    }

    Value parseArray() {
        get();  // '['
        Value v;
        v.type = Type::Array;
        skipWs();
        if (peek() == ']') {
            get();
            return v;
        }
        while (true) {
            v.arr.push_back(parseValue());
            skipWs();
            char c = get();
            if (c == ']') break;
            if (c != ',') throw std::runtime_error("Expected ',' or ']' in array");
        }
        return v;
    }

    Value parseObject() {
        get();  // '{'
        Value v;
        v.type = Type::Object;
        skipWs();
        if (peek() == '}') {
            get();
            return v;
        }
        while (true) {
            skipWs();
            if (peek() != '"') throw std::runtime_error("Expected string key in object");
            std::string key = parseString();
            skipWs();
            if (get() != ':') throw std::runtime_error("Expected ':' in object");
            v.obj[key] = parseValue();
            skipWs();
            char c = get();
            if (c == '}') break;
            if (c != ',') throw std::runtime_error("Expected ',' or '}' in object");
        }
        return v;
    }
};

inline bool loadFile(const std::string& path, Value& out) {
    std::ifstream ifs(path);
    if (!ifs.is_open()) return false;
    std::ostringstream ss;
    ss << ifs.rdbuf();
    Parser p(ss.str());
    out = p.parse();
    return true;
}

}  // namespace minjson
