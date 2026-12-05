#pragma once

#include <algorithm>
#include <array>
#include <cctype>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace deep_gemm::urma_bench {

constexpr char kDefaultRootInfoPath[] = "/etc/hccl_rootinfo.json";
constexpr char kExpRootInfoPathEnv[] = "EXP_URMA_ROOTINFO_PATH";
constexpr char kTilexrRootInfoPathEnv[] = "TILEXR_UDMA_ROOTINFO_PATH";

struct Eid16 {
    std::array<uint8_t, 16> raw{};

    bool operator==(const Eid16& other) const { return raw == other.raw; }
    bool operator!=(const Eid16& other) const { return raw != other.raw; }
    bool operator<(const Eid16& other) const { return raw < other.raw; }
};

inline Eid16 reverse_eid(const Eid16& eid) {
    Eid16 swapped{};
    for (size_t i = 0; i < 16; ++i)
        swapped.raw[i] = eid.raw[15 - i];
    return swapped;
}

inline std::string format_eid_hex(const Eid16& eid) {
    static constexpr char kHex[] = "0123456789abcdef";
    std::string out(32, '0');
    for (size_t i = 0; i < 16; ++i) {
        out[i * 2] = kHex[(eid.raw[i] >> 4) & 0xFU];
        out[i * 2 + 1] = kHex[eid.raw[i] & 0xFU];
    }
    return out;
}

inline std::string format_bytes_hex(const uint8_t* data, size_t len) {
    static constexpr char kHex[] = "0123456789abcdef";
    std::string out;
    out.reserve(len * 2);
    for (size_t i = 0; i < len; ++i) {
        out.push_back(kHex[(data[i] >> 4) & 0xFU]);
        out.push_back(kHex[data[i] & 0xFU]);
    }
    return out;
}

inline bool parse_eid_hex(const std::string& text, Eid16& eid) {
    if (text.size() != 32)
        return false;
    Eid16 parsed{};
    for (size_t i = 0; i < 16; ++i) {
        uint32_t value = 0;
        for (size_t half = 0; half < 2; ++half) {
            const char ch = text[i * 2 + half];
            uint32_t digit = 0;
            if (ch >= '0' && ch <= '9') {
                digit = static_cast<uint32_t>(ch - '0');
            } else if (ch >= 'a' && ch <= 'f') {
                digit = static_cast<uint32_t>(ch - 'a' + 10);
            } else if (ch >= 'A' && ch <= 'F') {
                digit = static_cast<uint32_t>(ch - 'A' + 10);
            } else {
                return false;
            }
            value = (value << 4) | digit;
        }
        parsed.raw[i] = static_cast<uint8_t>(value);
    }
    eid = parsed;
    return true;
}

inline bool parse_eid_ipv6(const std::string& text, Eid16& eid) {
    if (text.empty() || text.find(':') == std::string::npos)
        return false;
    std::vector<uint16_t> head_groups;
    std::vector<uint16_t> tail_groups;
    bool seen_double_colon = false;

    auto parse_group = [](const std::string& token, uint16_t& out) -> bool {
        if (token.empty() || token.size() > 4)
            return false;
        uint32_t value = 0;
        for (char ch : token) {
            uint32_t digit = 0;
            if (ch >= '0' && ch <= '9') {
                digit = static_cast<uint32_t>(ch - '0');
            } else if (ch >= 'a' && ch <= 'f') {
                digit = static_cast<uint32_t>(ch - 'a' + 10);
            } else if (ch >= 'A' && ch <= 'F') {
                digit = static_cast<uint32_t>(ch - 'A' + 10);
            } else {
                return false;
            }
            value = (value << 4) | digit;
        }
        out = static_cast<uint16_t>(value);
        return true;
    };

    size_t pos = 0;
    while (pos < text.size()) {
        if (text[pos] == ':') {
            if (pos + 1 < text.size() && text[pos + 1] == ':') {
                if (seen_double_colon)
                    return false;
                seen_double_colon = true;
                pos += 2;
                continue;
            }
            return false;
        }
        size_t next = text.find(':', pos);
        const std::string token = next == std::string::npos ? text.substr(pos) : text.substr(pos, next - pos);
        uint16_t group = 0;
        if (!parse_group(token, group))
            return false;
        (seen_double_colon ? tail_groups : head_groups).push_back(group);
        if (next == std::string::npos)
            break;
        if (next + 1 < text.size() && text[next + 1] == ':') {
            if (seen_double_colon)
                return false;
            seen_double_colon = true;
            pos = next + 2;
        } else {
            pos = next + 1;
            if (pos == text.size())
                return false;
        }
    }

    if (seen_double_colon) {
        if (head_groups.size() + tail_groups.size() >= 8)
            return false;
    } else if (head_groups.size() != 8) {
        return false;
    }

    std::array<uint16_t, 8> groups{};
    for (size_t i = 0; i < head_groups.size(); ++i)
        groups[i] = head_groups[i];
    const size_t tail_start = 8 - tail_groups.size();
    for (size_t i = 0; i < tail_groups.size(); ++i)
        groups[tail_start + i] = tail_groups[i];

    Eid16 parsed{};
    for (size_t i = 0; i < 8; ++i) {
        parsed.raw[i * 2] = static_cast<uint8_t>((groups[i] >> 8) & 0xFFU);
        parsed.raw[i * 2 + 1] = static_cast<uint8_t>(groups[i] & 0xFFU);
    }
    eid = parsed;
    return true;
}

enum class EidMatchKind : uint32_t {
    kNone = 0,
    kRawDirect = 1,
    kRawReversed = 2,
    kAsciiText = 3,
};

inline EidMatchKind match_comm_addr_raws(const uint8_t* raws, size_t raw_size, const Eid16& target) {
    if (raws == nullptr || raw_size == 0)
        return EidMatchKind::kNone;

    if (raw_size >= 16) {
        bool trailing_zero = true;
        for (size_t i = 16; i < raw_size; ++i) {
            if (raws[i] != 0) {
                trailing_zero = false;
                break;
            }
        }
        if (trailing_zero) {
            if (std::memcmp(raws, target.raw.data(), 16) == 0)
                return EidMatchKind::kRawDirect;
            const Eid16 reversed = reverse_eid(target);
            if (std::memcmp(raws, reversed.raw.data(), 16) == 0)
                return EidMatchKind::kRawReversed;
        }
    }

    // Fallback: some Hcomm address types store NUL-terminated hex or IPv6 text in raws.
    size_t text_len = 0;
    while (text_len < raw_size && raws[text_len] != 0)
        ++text_len;
    if (text_len >= 2) {
        bool printable = true;
        for (size_t i = 0; i < text_len; ++i) {
            if (!std::isprint(raws[i])) {
                printable = false;
                break;
            }
        }
        if (printable) {
            const std::string text(reinterpret_cast<const char*>(raws), text_len);
            Eid16 parsed{};
            if (parse_eid_hex(text, parsed) || parse_eid_ipv6(text, parsed)) {
                if (parsed == target || reverse_eid(parsed) == target)
                    return EidMatchKind::kAsciiText;
            }
        }
    }
    return EidMatchKind::kNone;
}

struct RootInfo {
    std::string topo_path;
    uint32_t device_id_offset = 0;
    uint32_t eid_count = 0;
    std::map<uint32_t, uint32_t> device_to_local_id;
    std::map<uint32_t, std::map<std::string, uint32_t>> port_to_eid_by_local_id;
    std::map<uint32_t, std::map<uint32_t, Eid16>> eid_by_local_id;
    std::map<uint32_t, std::map<uint32_t, uint32_t>> port_count_by_eid_by_local_id;
};

struct TopologyEdge {
    uint32_t local_a = 0;
    uint32_t local_b = 0;
    std::vector<std::string> local_a_ports;
    std::vector<std::string> local_b_ports;
};

namespace detail {

enum class JsonType { kNull, kBool, kNumber, kString, kArray, kObject };

struct JsonValue {
    JsonType type = JsonType::kNull;
    bool bool_value = false;
    int64_t int_value = 0;
    bool is_integer = false;
    std::string string_value;
    std::vector<JsonValue> array_value;
    std::map<std::string, JsonValue> object_value;
};

class JsonParser {
public:
    explicit JsonParser(const std::string& input) : input_(input) {}

    bool parse(JsonValue& root, std::string* error) {
        skip_ws();
        if (!parse_value(root, error))
            return false;
        skip_ws();
        if (pos_ != input_.size()) {
            set_error(error, "Unexpected trailing characters in JSON");
            return false;
        }
        return true;
    }

private:
    static void set_error(std::string* error, const std::string& msg) {
        if (error != nullptr)
            *error = msg;
    }

    void skip_ws() {
        while (pos_ < input_.size() &&
               std::isspace(static_cast<unsigned char>(input_[pos_])))
            ++pos_;
    }

    bool parse_value(JsonValue& out, std::string* error) {
        skip_ws();
        if (pos_ >= input_.size()) {
            set_error(error, "Unexpected end of JSON");
            return false;
        }
        const char ch = input_[pos_];
        if (ch == '{')
            return parse_object(out, error);
        if (ch == '[')
            return parse_array(out, error);
        if (ch == '"') {
            out = JsonValue{};
            out.type = JsonType::kString;
            return parse_string(out.string_value, error);
        }
        if (ch == 't' && input_.compare(pos_, 4, "true") == 0) {
            pos_ += 4;
            out = JsonValue{};
            out.type = JsonType::kBool;
            out.bool_value = true;
            return true;
        }
        if (ch == 'f' && input_.compare(pos_, 5, "false") == 0) {
            pos_ += 5;
            out = JsonValue{};
            out.type = JsonType::kBool;
            out.bool_value = false;
            return true;
        }
        if (ch == 'n' && input_.compare(pos_, 4, "null") == 0) {
            pos_ += 4;
            out = JsonValue{};
            out.type = JsonType::kNull;
            return true;
        }
        if (ch == '-' || (ch >= '0' && ch <= '9'))
            return parse_number(out, error);
        set_error(error, "Invalid JSON token");
        return false;
    }

    bool parse_string(std::string& out, std::string* error) {
        if (pos_ >= input_.size() || input_[pos_] != '"') {
            set_error(error, "Expected string opening quote");
            return false;
        }
        ++pos_;
        out.clear();
        while (pos_ < input_.size()) {
            const char ch = input_[pos_++];
            if (ch == '"')
                return true;
            if (ch == '\\') {
                if (pos_ >= input_.size()) {
                    set_error(error, "Unterminated string escape");
                    return false;
                }
                const char esc = input_[pos_++];
                switch (esc) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        if (pos_ + 4 > input_.size()) {
                            set_error(error, "Incomplete unicode escape");
                            return false;
                        }
                        uint32_t code = 0;
                        for (int i = 0; i < 4; ++i) {
                            const char hex = input_[pos_++];
                            code <<= 4;
                            if (hex >= '0' && hex <= '9') code |= static_cast<uint32_t>(hex - '0');
                            else if (hex >= 'a' && hex <= 'f') code |= static_cast<uint32_t>(hex - 'a' + 10);
                            else if (hex >= 'A' && hex <= 'F') code |= static_cast<uint32_t>(hex - 'A' + 10);
                            else {
                                set_error(error, "Invalid unicode escape");
                                return false;
                            }
                        }
                        out.push_back(code < 128 ? static_cast<char>(code) : '?');
                        break;
                    }
                    default:
                        set_error(error, "Unknown string escape");
                        return false;
                }
            } else {
                out.push_back(ch);
            }
        }
        set_error(error, "Unterminated JSON string");
        return false;
    }

    bool parse_number(JsonValue& out, std::string* error) {
        const size_t start = pos_;
        if (input_[pos_] == '-')
            ++pos_;
        if (pos_ >= input_.size() || !std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
            set_error(error, "Invalid JSON number");
            return false;
        }
        while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_])))
            ++pos_;
        bool is_int = true;
        if (pos_ < input_.size() && input_[pos_] == '.') {
            is_int = false;
            ++pos_;
            if (pos_ >= input_.size() || !std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
                set_error(error, "Invalid JSON fractional number");
                return false;
            }
            while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_])))
                ++pos_;
        }
        if (pos_ < input_.size() && (input_[pos_] == 'e' || input_[pos_] == 'E')) {
            is_int = false;
            ++pos_;
            if (pos_ < input_.size() && (input_[pos_] == '+' || input_[pos_] == '-'))
                ++pos_;
            if (pos_ >= input_.size() || !std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
                set_error(error, "Invalid JSON exponent");
                return false;
            }
            while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_])))
                ++pos_;
        }
        out = JsonValue{};
        out.type = JsonType::kNumber;
        out.is_integer = is_int;
        if (is_int) {
            try {
                out.int_value = std::stoll(input_.substr(start, pos_ - start));
            } catch (...) {
                out.is_integer = false;
            }
        }
        return true;
    }

    bool parse_array(JsonValue& out, std::string* error) {
        ++pos_; // '['
        out = JsonValue{};
        out.type = JsonType::kArray;
        skip_ws();
        if (pos_ < input_.size() && input_[pos_] == ']') {
            ++pos_;
            return true;
        }
        while (pos_ < input_.size()) {
            JsonValue elem;
            if (!parse_value(elem, error))
                return false;
            out.array_value.push_back(std::move(elem));
            skip_ws();
            if (pos_ < input_.size() && input_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (pos_ < input_.size() && input_[pos_] == ']') {
                ++pos_;
                return true;
            }
            set_error(error, "Expected ',' or ']' in JSON array");
            return false;
        }
        set_error(error, "Unterminated JSON array");
        return false;
    }

    bool parse_object(JsonValue& out, std::string* error) {
        ++pos_; // '{'
        out = JsonValue{};
        out.type = JsonType::kObject;
        skip_ws();
        if (pos_ < input_.size() && input_[pos_] == '}') {
            ++pos_;
            return true;
        }
        while (pos_ < input_.size()) {
            skip_ws();
            std::string key;
            if (!parse_string(key, error))
                return false;
            skip_ws();
            if (pos_ >= input_.size() || input_[pos_] != ':') {
                set_error(error, "Expected ':' after JSON object key");
                return false;
            }
            ++pos_;
            JsonValue val;
            if (!parse_value(val, error))
                return false;
            out.object_value[std::move(key)] = std::move(val);
            skip_ws();
            if (pos_ < input_.size() && input_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (pos_ < input_.size() && input_[pos_] == '}') {
                ++pos_;
                return true;
            }
            set_error(error, "Expected ',' or '}' in JSON object");
            return false;
        }
        set_error(error, "Unterminated JSON object");
        return false;
    }

    const std::string& input_;
    size_t pos_ = 0;
};

inline const JsonValue* find_member(const JsonValue& obj, const std::string& key) {
    if (obj.type != JsonType::kObject)
        return nullptr;
    const auto it = obj.object_value.find(key);
    return it == obj.object_value.end() ? nullptr : &it->second;
}

inline const JsonValue* find_first_member_recursive(const JsonValue& node, const std::string& key) {
    if (node.type == JsonType::kObject) {
        if (const auto* direct = find_member(node, key); direct != nullptr)
            return direct;
        for (const auto& [_, child] : node.object_value) {
            if (const auto* found = find_first_member_recursive(child, key); found != nullptr)
                return found;
        }
    } else if (node.type == JsonType::kArray) {
        for (const auto& child : node.array_value) {
            if (const auto* found = find_first_member_recursive(child, key); found != nullptr)
                return found;
        }
    }
    return nullptr;
}

inline void collect_objects_with_member(const JsonValue& node, const std::string& key,
                                        std::vector<const JsonValue*>& out) {
    if (node.type == JsonType::kObject) {
        if (find_member(node, key) != nullptr)
            out.push_back(&node);
        for (const auto& [_, child] : node.object_value)
            collect_objects_with_member(child, key, out);
    } else if (node.type == JsonType::kArray) {
        for (const auto& child : node.array_value)
            collect_objects_with_member(child, key, out);
    }
}

inline bool json_uint32(const JsonValue* val, uint32_t& out) {
    if (val == nullptr)
        return false;
    if (val->type == JsonType::kNumber && val->is_integer &&
        val->int_value >= 0 && val->int_value <= static_cast<int64_t>(UINT32_MAX)) {
        out = static_cast<uint32_t>(val->int_value);
        return true;
    }
    if (val->type == JsonType::kString && !val->string_value.empty()) {
        for (char ch : val->string_value) {
            if (!std::isdigit(static_cast<unsigned char>(ch)))
                return false;
        }
        try {
            const unsigned long parsed = std::stoul(val->string_value);
            if (parsed > UINT32_MAX)
                return false;
            out = static_cast<uint32_t>(parsed);
            return true;
        } catch (...) {
            return false;
        }
    }
    return false;
}

inline bool json_string_array(const JsonValue* val, std::vector<std::string>& out) {
    if (val == nullptr || val->type != JsonType::kArray)
        return false;
    out.clear();
    out.reserve(val->array_value.size());
    for (const auto& item : val->array_value) {
        if (item.type != JsonType::kString)
            return false;
        out.push_back(item.string_value);
    }
    return true;
}

inline std::string read_text_file(const std::string& path) {
    std::ifstream file(path);
    if (!file.is_open())
        return {};
    std::ostringstream ss;
    ss << file.rdbuf();
    return ss.str();
}

} // namespace detail

inline bool parse_root_info_json(const std::string& json, RootInfo& root_info, std::string* error = nullptr) {
    root_info = {};
    detail::JsonValue doc;
    detail::JsonParser parser(json);
    if (!parser.parse(doc, error))
        return false;

    const auto* topo_path = detail::find_first_member_recursive(doc, "topo_file_path");
    if (topo_path != nullptr && topo_path->type == detail::JsonType::kString)
        root_info.topo_path = topo_path->string_value;

    std::vector<const detail::JsonValue*> rank_objects;
    detail::collect_objects_with_member(doc, "device_id", rank_objects);
    if (rank_objects.empty()) {
        if (error) *error = "RootInfo contains no device_id entries";
        return false;
    }

    uint32_t first_eid_count = 0;
    uint32_t min_device_id = std::numeric_limits<uint32_t>::max();
    for (const auto* rank_obj : rank_objects) {
        uint32_t device_id = 0;
        uint32_t local_id = 0;
        if (!detail::json_uint32(detail::find_member(*rank_obj, "device_id"), device_id) ||
            !detail::json_uint32(detail::find_member(*rank_obj, "local_id"), local_id)) {
            if (error) *error = "RootInfo device entry requires uint32 device_id and local_id";
            root_info = {};
            return false;
        }
        if (!root_info.device_to_local_id.emplace(device_id, local_id).second ||
            root_info.eid_by_local_id.count(local_id) != 0) {
            if (error) *error = "RootInfo contains duplicate device_id or local_id";
            root_info = {};
            return false;
        }
        min_device_id = std::min(min_device_id, device_id);

        std::vector<const detail::JsonValue*> addr_objects;
        detail::collect_objects_with_member(*rank_obj, "addr", addr_objects);
        uint32_t eid_index = 0;
        for (const auto* addr_obj : addr_objects) {
            const auto* addr_val = detail::find_member(*addr_obj, "addr");
            const auto* ports_val = detail::find_member(*addr_obj, "ports");
            std::vector<std::string> ports;
            Eid16 eid{};
            if (addr_val == nullptr || addr_val->type != detail::JsonType::kString ||
                (!parse_eid_hex(addr_val->string_value, eid) &&
                 !parse_eid_ipv6(addr_val->string_value, eid)) ||
                !detail::json_string_array(ports_val, ports)) {
                if (error) *error = "RootInfo EID entry requires valid addr and ports array";
                root_info = {};
                return false;
            }
            root_info.eid_by_local_id[local_id][eid_index] = eid;
            root_info.port_count_by_eid_by_local_id[local_id][eid_index] = static_cast<uint32_t>(ports.size());
            for (const auto& port : ports) {
                if (port.empty() || !root_info.port_to_eid_by_local_id[local_id].emplace(port, eid_index).second) {
                    if (error) *error = "RootInfo contains empty or duplicate local port";
                    root_info = {};
                    return false;
                }
            }
            ++eid_index;
        }
        if (eid_index == 0) {
            if (error) *error = "RootInfo device entry contains no EIDs";
            root_info = {};
            return false;
        }
        if (first_eid_count == 0) {
            first_eid_count = eid_index;
        } else if (eid_index != first_eid_count) {
            if (error) *error = "RootInfo devices have inconsistent EID counts";
            root_info = {};
            return false;
        }
    }

    root_info.device_id_offset = min_device_id;
    root_info.eid_count = first_eid_count;
    return true;
}

inline bool load_root_info_from_path(const std::string& path, RootInfo& root_info, std::string* error = nullptr) {
    if (path.empty()) {
        if (error) *error = "RootInfo path is empty";
        return false;
    }
    const std::string content = detail::read_text_file(path);
    if (content.empty()) {
        if (error) *error = "Failed to read RootInfo file: " + path;
        return false;
    }
    return parse_root_info_json(content, root_info, error);
}

inline std::string resolve_root_info_path(const std::string& override_path = {}) {
    if (!override_path.empty())
        return override_path;
    if (const char* env = std::getenv(kExpRootInfoPathEnv); env != nullptr && env[0] != '\0')
        return env;
    if (const char* env = std::getenv(kTilexrRootInfoPathEnv); env != nullptr && env[0] != '\0')
        return env;
    return kDefaultRootInfoPath;
}

inline bool load_root_info(RootInfo& root_info, const std::string& override_path = {}, std::string* error = nullptr) {
    return load_root_info_from_path(resolve_root_info_path(override_path), root_info, error);
}

inline bool parse_topology_json(const std::string& json, std::vector<TopologyEdge>& edges,
                                std::string* error = nullptr) {
    edges.clear();
    detail::JsonValue doc;
    detail::JsonParser parser(json);
    if (!parser.parse(doc, error))
        return false;

    std::vector<const detail::JsonValue*> edge_objects;
    detail::collect_objects_with_member(doc, "local_a", edge_objects);
    for (const auto* edge_obj : edge_objects) {
        const auto* local_b = detail::find_member(*edge_obj, "local_b");
        const auto* local_b_ports = detail::find_member(*edge_obj, "local_b_ports");
        if (local_b == nullptr && local_b_ports == nullptr)
            continue;
        TopologyEdge edge{};
        if (!detail::json_uint32(detail::find_member(*edge_obj, "local_a"), edge.local_a) ||
            !detail::json_uint32(local_b, edge.local_b) ||
            !detail::json_string_array(detail::find_member(*edge_obj, "local_a_ports"), edge.local_a_ports) ||
            !detail::json_string_array(local_b_ports, edge.local_b_ports) ||
            edge.local_a_ports.empty() || edge.local_b_ports.empty()) {
            edges.clear();
            if (error) *error = "Topology edge requires local IDs and non-empty port arrays";
            return false;
        }
        edges.push_back(std::move(edge));
    }
    if (edges.empty()) {
        if (error) *error = "Topology contains no edges";
        return false;
    }
    return true;
}

inline bool load_topology_from_path(const std::string& path, std::vector<TopologyEdge>& edges,
                                    std::string* error = nullptr) {
    const std::string content = detail::read_text_file(path);
    if (content.empty()) {
        edges.clear();
        if (error) *error = "Failed to read topology file: " + path;
        return false;
    }
    return parse_topology_json(content, edges, error);
}

inline bool resolve_local_id(const RootInfo& root_info, uint32_t device_id, uint32_t& local_id) {
    if (device_id <= std::numeric_limits<uint32_t>::max() - root_info.device_id_offset) {
        const auto it = root_info.device_to_local_id.find(device_id + root_info.device_id_offset);
        if (it != root_info.device_to_local_id.end()) {
            local_id = it->second;
            return true;
        }
    }
    const auto direct = root_info.device_to_local_id.find(device_id);
    if (direct == root_info.device_to_local_id.end())
        return false;
    local_id = direct->second;
    return true;
}

inline bool resolve_port_count_eid(const RootInfo& root_info, uint32_t local_id, uint32_t port_count,
                                   uint32_t& eid_index, Eid16& eid) {
    if (port_count == 0)
        return false;
    const auto count_it = root_info.port_count_by_eid_by_local_id.find(local_id);
    const auto eid_it = root_info.eid_by_local_id.find(local_id);
    if (count_it == root_info.port_count_by_eid_by_local_id.end() ||
        eid_it == root_info.eid_by_local_id.end())
        return false;
    for (const auto& [idx, ports] : count_it->second) {
        if (ports == port_count) {
            const auto found = eid_it->second.find(idx);
            if (found != eid_it->second.end()) {
                eid_index = idx;
                eid = found->second;
                return true;
            }
        }
    }
    return false;
}

inline bool resolve_topology_eid(const RootInfo& root_info, const std::vector<TopologyEdge>& edges,
                                 uint32_t local_id, uint32_t peer_local_id,
                                 uint32_t& eid_index, Eid16& eid) {
    std::string local_port;
    for (const auto& edge : edges) {
        if (edge.local_a == local_id && edge.local_b == peer_local_id) {
            local_port = edge.local_a_ports[0];
            break;
        }
        if (edge.local_b == local_id && edge.local_a == peer_local_id) {
            local_port = edge.local_b_ports[0];
            break;
        }
    }
    const auto port_map_it = root_info.port_to_eid_by_local_id.find(local_id);
    if (local_port.empty() || port_map_it == root_info.port_to_eid_by_local_id.end())
        return false;
    const auto port_it = port_map_it->second.find(local_port);
    if (port_it == port_map_it->second.end())
        return false;
    const auto eid_map_it = root_info.eid_by_local_id.find(local_id);
    if (eid_map_it == root_info.eid_by_local_id.end())
        return false;
    const auto eid_it = eid_map_it->second.find(port_it->second);
    if (eid_it == eid_map_it->second.end())
        return false;
    eid_index = port_it->second;
    eid = eid_it->second;
    return true;
}

inline bool classify_local_comm_addr(const RootInfo& root_info, uint32_t local_id,
                                     const uint8_t* raws, size_t raw_size,
                                     uint32_t& eid_index, uint32_t& port_count,
                                     EidMatchKind* match_kind = nullptr) {
    const auto eid_map_it = root_info.eid_by_local_id.find(local_id);
    const auto count_map_it = root_info.port_count_by_eid_by_local_id.find(local_id);
    if (eid_map_it == root_info.eid_by_local_id.end() ||
        count_map_it == root_info.port_count_by_eid_by_local_id.end())
        return false;
    for (const auto& [idx, candidate] : eid_map_it->second) {
        const auto kind = match_comm_addr_raws(raws, raw_size, candidate);
        if (kind != EidMatchKind::kNone) {
            eid_index = idx;
            const auto count_it = count_map_it->second.find(idx);
            port_count = count_it == count_map_it->second.end() ? 0U : count_it->second;
            if (match_kind != nullptr)
                *match_kind = kind;
            return true;
        }
    }
    return false;
}

} // namespace deep_gemm::urma_bench
