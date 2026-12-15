// SPDX-License-Identifier: BSD-3-Clause
//
// A named-value preset file for the inference plug-in's engine controls.
//
// The host persists parameters with the project, but a user has no portable
// file that carries one look between projects or machines. This writer/reader
// follows references/generators.md section 9: every engine control appears with
// its kind, choices are written as option text rather than an index, only the
// name is trimmed, an integer that does not fit int is skipped and counted, and
// the load path refreshes control visibility after all values are applied.
#ifndef AIOFX_PRESET_H
#define AIOFX_PRESET_H

#include <functional>
#include <string>
#include <vector>

namespace aiofx {

enum class PresetKind { Int, Double, Choice, String };

struct PresetControl {
    std::string name;
    PresetKind kind = PresetKind::String;
    // Option text in menu order. Used only for PresetKind::Choice: the file
    // carries the text, and the reader refuses an index or a missing option.
    std::vector<std::string> options;
    std::function<std::string()> get;
    std::function<void(const std::string&)> set;
};

struct PresetLoadReport {
    int applied = 0;
    int skippedIntegers = 0;
    int skippedChoices = 0;
    int skippedUnknown = 0;
    int skippedMalformed = 0;
};

/// The `kind` token written in the file for `kind`.
const char* PresetKindName(PresetKind kind);

/// The preset file text, without writing it to disk.
std::string FormatPreset(const std::vector<PresetControl>& controls);

/// Writes every control to `path`, replacing the file. Returns false and sets
/// `error` when the file cannot be written.
bool WritePreset(const std::string& path, const std::vector<PresetControl>& controls,
                 std::string* error = nullptr);

/// Applies the values in `path` to `controls`. A value that is out of range, a
/// choice that is not an option text, an unknown control or a malformed line is
/// skipped and counted in `report`; it is not an error. Returns false only when
/// the file cannot be read. Calls `refreshVisibility` once after all values
/// have been applied, so a control that depends on another is updated too.
bool ReadPreset(const std::string& path, const std::vector<PresetControl>& controls,
                const std::function<void()>& refreshVisibility = {},
                PresetLoadReport* report = nullptr, std::string* error = nullptr);

/// The engine controls the inference plug-in saves. The callback table lets the
/// plug-in bind OFX parameters and the host test bind plain variables, so both
/// exercise the same names, kinds and option texts.
struct InferencePresetCallbacks {
    std::function<int()> getTileSize;
    std::function<void(int)> setTileSize;
    std::function<int()> getHalo;
    std::function<void(int)> setHalo;
    std::function<int()> getDeviceMode;
    std::function<void(int)> setDeviceMode;
    std::function<int()> getPrecision;
    std::function<void(int)> setPrecision;
};

std::vector<PresetControl> MakeInferencePresetControls(const InferencePresetCallbacks& callbacks);

} // namespace aiofx

#endif // AIOFX_PRESET_H
