// SPDX-License-Identifier: BSD-3-Clause
//
// Preset file writer and reader. See Preset.h and generators.md section 9.

#include "Preset.h"

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <sstream>
#include <system_error>

namespace aiofx {
namespace {

std::string TrimName(const std::string& text)
{
    const char* const whitespace = " \t\r\n";
    const size_t first = text.find_first_not_of(whitespace);
    if (first == std::string::npos) {
        return std::string();
    }
    const size_t last = text.find_last_not_of(whitespace);
    return text.substr(first, last - first + 1);
}

std::string FormatDouble(double value)
{
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.17g", value);
    return std::string(buffer);
}

bool ParseInt(const std::string& text, int* value)
{
    if (text.empty() || text.find_first_of(" \t\r\n") != std::string::npos) {
        return false;
    }
    // from_chars takes no leading whitespace or plus sign; whitespace is
    // refused above so the text is one token, and a plus sign is consumed
    // here. It also avoids the C23 strtol entry points, which would raise the
    // bundle's glibc floor to 2.38 on a build host with glibc 2.38 or newer
    // (references/cmake-and-linking.md section 5).
    const char* first = text.data();
    const char* last = first + text.size();
    if (*first == '+') {
        ++first;
    }
    if (first == last) {
        return false;
    }
    long long parsed = 0;
    const std::from_chars_result result = std::from_chars(first, last, parsed, 10);
    if (result.ec != std::errc() || result.ptr != last) {
        return false;
    }
    if (parsed < static_cast<long long>(std::numeric_limits<int>::min()) ||
        parsed > static_cast<long long>(std::numeric_limits<int>::max())) {
        return false;
    }
    *value = static_cast<int>(parsed);
    return true;
}

bool ParseDouble(const std::string& text, double* value)
{
    if (text.empty() || text.find_first_of(" \t\r\n") != std::string::npos) {
        return false;
    }
    errno = 0;
    char* end = nullptr;
    const double parsed = std::strtod(text.c_str(), &end);
    if (errno == ERANGE || end != text.c_str() + text.size() || !std::isfinite(parsed)) {
        return false;
    }
    *value = parsed;
    return true;
}

bool KindMatches(const std::string& token, PresetKind kind)
{
    return token == PresetKindName(kind);
}

} // namespace

const char* PresetKindName(PresetKind kind)
{
    switch (kind) {
        case PresetKind::Int: return "int";
        case PresetKind::Double: return "double";
        case PresetKind::Choice: return "choice";
        case PresetKind::String: return "string";
    }
    return "string";
}

std::string FormatPreset(const std::vector<PresetControl>& controls)
{
    std::ostringstream out;
    out << "# ofx-plugin-preset 1\n";
    for (const PresetControl& control : controls) {
        out << control.name << '=' << PresetKindName(control.kind) << '=' << control.get()
            << '\n';
    }
    return out.str();
}

bool WritePreset(const std::string& path, const std::vector<PresetControl>& controls,
                 std::string* error)
{
    std::ofstream out(path.c_str(), std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error != nullptr) {
            *error = "cannot open '" + path + "' for writing";
        }
        return false;
    }
    out << FormatPreset(controls);
    if (!out.good()) {
        if (error != nullptr) {
            *error = "cannot write '" + path + "'";
        }
        return false;
    }
    return true;
}

bool ReadPreset(const std::string& path, const std::vector<PresetControl>& controls,
                const std::function<void()>& refreshVisibility, PresetLoadReport* report,
                std::string* error)
{
    std::ifstream in(path.c_str(), std::ios::binary);
    if (!in) {
        if (error != nullptr) {
            *error = "cannot open '" + path + "' for reading";
        }
        return false;
    }

    PresetLoadReport counts;
    std::string line;
    while (std::getline(in, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        const std::string trimmed = TrimName(line);
        if (trimmed.empty() || trimmed[0] == '#') {
            continue;
        }
        const size_t firstEquals = line.find('=');
        if (firstEquals == std::string::npos) {
            ++counts.skippedMalformed;
            continue;
        }
        const std::string name = TrimName(line.substr(0, firstEquals));
        const std::string rest = line.substr(firstEquals + 1);
        const size_t secondEquals = rest.find('=');
        if (name.empty() || secondEquals == std::string::npos) {
            ++counts.skippedMalformed;
            continue;
        }
        const std::string kindToken = TrimName(rest.substr(0, secondEquals));
        // The value is never trimmed: a prompt that ends in spaces must
        // round-trip exactly.
        const std::string value = rest.substr(secondEquals + 1);

        const auto controlIt = std::find_if(controls.begin(), controls.end(),
                                           [&](const PresetControl& candidate) {
                                               return candidate.name == name;
                                           });
        const PresetControl* control = controlIt == controls.end() ? nullptr : &*controlIt;
        if (control == nullptr) {
            ++counts.skippedUnknown;
            continue;
        }
        if (!KindMatches(kindToken, control->kind)) {
            ++counts.skippedMalformed;
            continue;
        }

        switch (control->kind) {
            case PresetKind::Int: {
                int parsed = 0;
                if (!ParseInt(value, &parsed)) {
                    ++counts.skippedIntegers;
                    continue;
                }
                control->set(std::to_string(parsed));
                ++counts.applied;
                break;
            }
            case PresetKind::Double: {
                double parsed = 0.0;
                if (!ParseDouble(value, &parsed)) {
                    ++counts.skippedMalformed;
                    continue;
                }
                control->set(FormatDouble(parsed));
                ++counts.applied;
                break;
            }
            case PresetKind::Choice: {
                const bool optionFound = std::any_of(control->options.begin(),
                                                     control->options.end(),
                                                     [&](const std::string& option) {
                                                         return option == value;
                                                     });
                if (!optionFound) {
                    ++counts.skippedChoices;
                    continue;
                }
                control->set(value);
                ++counts.applied;
                break;
            }
            case PresetKind::String:
                control->set(value);
                ++counts.applied;
                break;
        }
    }

    if (refreshVisibility) {
        refreshVisibility();
    }
    if (report != nullptr) {
        *report = counts;
    }
    return true;
}

std::vector<PresetControl> MakeInferencePresetControls(const InferencePresetCallbacks& callbacks)
{
    const std::vector<std::string> deviceOptions = {
        "Auto (CUDA first)",
        "CUDA",
        "CPU",
    };
    const std::vector<std::string> precisionOptions = {
        "FP32 (tf32 off)",
        "TF32",
    };

    std::vector<PresetControl> controls;
    controls.push_back(PresetControl{
        "tileSize",
        PresetKind::Int,
        {},
        [callbacks] { return std::to_string(callbacks.getTileSize()); },
        [callbacks](const std::string& value) {
            int parsed = 0;
            if (ParseInt(value, &parsed)) {
                callbacks.setTileSize(parsed);
            }
        },
    });
    controls.push_back(PresetControl{
        "halo",
        PresetKind::Int,
        {},
        [callbacks] { return std::to_string(callbacks.getHalo()); },
        [callbacks](const std::string& value) {
            int parsed = 0;
            if (ParseInt(value, &parsed)) {
                callbacks.setHalo(parsed);
            }
        },
    });
    controls.push_back(PresetControl{
        "deviceMode",
        PresetKind::Choice,
        deviceOptions,
        [callbacks, deviceOptions] {
            const int index = callbacks.getDeviceMode();
            return index >= 0 && index < static_cast<int>(deviceOptions.size())
                       ? deviceOptions[static_cast<size_t>(index)]
                       : deviceOptions[0];
        },
        [callbacks, deviceOptions](const std::string& value) {
            const auto found = std::find(deviceOptions.begin(), deviceOptions.end(), value);
            if (found != deviceOptions.end()) {
                callbacks.setDeviceMode(static_cast<int>(found - deviceOptions.begin()));
            }
        },
    });
    controls.push_back(PresetControl{
        "precision",
        PresetKind::Choice,
        precisionOptions,
        [callbacks, precisionOptions] {
            const int index = callbacks.getPrecision();
            return index >= 0 && index < static_cast<int>(precisionOptions.size())
                       ? precisionOptions[static_cast<size_t>(index)]
                       : precisionOptions[0];
        },
        [callbacks, precisionOptions](const std::string& value) {
            const auto found = std::find(precisionOptions.begin(), precisionOptions.end(), value);
            if (found != precisionOptions.end()) {
                callbacks.setPrecision(static_cast<int>(found - precisionOptions.begin()));
            }
        },
    });
    return controls;
}

} // namespace aiofx
