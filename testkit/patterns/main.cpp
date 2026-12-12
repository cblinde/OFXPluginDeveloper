// SPDX-License-Identifier: BSD-3-Clause
//
// The six plug-in patterns the third feedback pass found only in one project's
// notes (references/debugging-and-symptoms.md §9), as code with a check for each.
//
// This is the reference implementation a template copies from. It has no OFX
// dependency on purpose: the rules are about what the plug-in does with its own
// state, its own files and its own buffers, and a host is not needed to prove any
// of them. Every check prints one line, and the process exits non-zero on the
// first failure, naming it.
//
// Run it through tools/check-patterns.py, which builds this file and executes it.

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>

namespace patterns {

// ---------------------------------------------------------------------------
// 1. The choice menu is frozen after describe (feedback section 8.1)
// ---------------------------------------------------------------------------
// A host builds its menu from the descriptor once and never asks again, so an
// option added after describe is invisible in every host. What the plug-in does
// instead: a StringParam for the choice, and the list of what is available in the
// (disabled) Status field, refreshed by a push button.

struct ParamSpec {
    std::string name;
    std::string kind;  // "string", "choice" or "double"
    std::vector<std::string> options;
    double minimum = 0.0;
    double maximum = 0.0;
};

class Descriptors {
public:
    void add_string(const std::string& name) { params_.push_back({name, "string", {}, 0.0, 0.0}); }
    void add_double(const std::string& name, double minimum, double maximum) {
        ParamSpec spec{name, "double", {}, minimum, maximum};
        params_.push_back(spec);
    }
    void add_choice(const std::string& name, std::vector<std::string> options) {
        ParamSpec spec{name, "choice", std::move(options), 0.0, 0.0};
        params_.push_back(spec);
    }
    void freeze() { frozen_ = true; }
    bool frozen() const { return frozen_; }

    // The rule: no option may be added once the menu has been described. The
    // return value is what a caller has to check, because the alternative -
    // silently accepting it - is the bug.
    bool add_option(const std::string& name, const std::string& option) {
        if (frozen_) {
            return false;
        }
        for (auto& spec : params_) {
            if (spec.name == name && spec.kind == "choice") {
                spec.options.push_back(option);
                return true;
            }
        }
        return false;
    }

    const ParamSpec& spec(const std::string& name) const {
        for (const auto& spec : params_) {
            if (spec.name == name) {
                return spec;
            }
        }
        static const ParamSpec none{"", "", {}, 0.0, 0.0};
        return none;
    }
    const std::vector<ParamSpec>& params() const { return params_; }

private:
    std::vector<ParamSpec> params_;
    bool frozen_ = false;
};

// ---------------------------------------------------------------------------
// 2. A render must write no parameter, and no pixel, when it fails (8.3)
// ---------------------------------------------------------------------------

struct Instance {
    Descriptors descriptors;
    std::vector<std::pair<std::string, std::string>> writes;
    std::string status;
    bool rendering = false;
};

// Parameter writes are for creation, instanceChanged, push buttons and overlay
// drags. A write from a render marks the instance dirty, and a host that reacts by
// re-requesting the frame loops forever.
bool write_param(Instance& instance, const std::string& name, const std::string& value) {
    if (instance.rendering) {
        return false;
    }
    instance.writes.emplace_back(name, value);
    return true;
}

// The listing the push button publishes: the Status field, never the menu.
bool publish_listing(Instance& instance, const std::string& listing) {
    instance.status = listing;
    return write_param(instance, "status", listing);
}

struct Asset {
    std::string name;
    std::vector<double> points;
};

// The reader is reachable with anything a user can drag in: a truncated copy, a
// hand-edited file, a file from another tool (8.8). It validates everything and
// refuses by reason rather than returning a half-loaded set.
bool read_asset(const unsigned char* data, std::size_t size, Asset& out, std::string& why) {
    out = Asset{};
    if (data == nullptr || size == 0) {
        why = "empty asset";
        return false;
    }
    std::string text(reinterpret_cast<const char*>(data), size);
    const std::string magic = "ofxasset 1\n";
    if (text.compare(0, magic.size(), magic) != 0) {
        why = "bad magic";
        return false;
    }
    std::size_t cursor = magic.size();
    const std::string count_key = "count ";
    if (text.compare(cursor, count_key.size(), count_key) != 0) {
        why = "no count line";
        return false;
    }
    cursor += count_key.size();
    const std::size_t newline = text.find('\n', cursor);
    if (newline == std::string::npos) {
        why = "the count line does not end";
        return false;
    }
    long count = 0;
    try {
        count = std::stol(text.substr(cursor, newline - cursor));
    } catch (...) {
        why = "the count is not a number";
        return false;
    }
    if (count < 0 || count > 4096) {
        why = "count out of range";
        return false;
    }
    cursor = newline + 1;
    for (long index = 0; index < count; ++index) {
        const std::size_t end = text.find('\n', cursor);
        if (end == std::string::npos) {
            why = "a point line does not end";
            return false;
        }
        double value = 0.0;
        try {
            std::size_t used = 0;
            value = std::stod(text.substr(cursor, end - cursor), &used);
            if (used != end - cursor) {
                why = "a point line carries more than one number";
                return false;
            }
        } catch (...) {
            why = "a point is not a number";
            return false;
        }
        if (!std::isfinite(value) || std::fabs(value) > 1.0e6) {
            why = "a point is out of range";
            return false;
        }
        out.points.push_back(value);
        cursor = end + 1;
    }
    if (cursor != text.size()) {
        why = "trailing bytes";
        return false;
    }
    out.name = "asset";
    return true;
}

std::string write_asset(const Asset& asset) {
    std::string text = "ofxasset 1\ncount " + std::to_string(asset.points.size()) + "\n";
    for (const double point : asset.points) {
        char buffer[64];
        std::snprintf(buffer, sizeof buffer, "%.6f\n", point);
        text += buffer;
    }
    return text;
}

// The render half of the rule: on failure the destination still holds whatever the
// caller put there, because the host hands over an uninitialised buffer and a
// "blank" render over it ships a frame full of nothing.
bool render(Instance& instance, const unsigned char* data, std::size_t size, float* destination,
            int width, int height, int count, std::string& why) {
    instance.rendering = true;
    Asset asset;
    const bool ok = read_asset(data, size, asset, why);
    if (!ok) {
        instance.rendering = false;
        return false;
    }
    const int values = width * height * count;
    for (int index = 0; index < values; ++index) {
        destination[index] = 1.0f;
    }
    instance.rendering = false;
    return true;
}

// ---------------------------------------------------------------------------
// 3. Anything the plug-in writes is per-user, and the folder is created first (8.5)
// ---------------------------------------------------------------------------

std::string user_documents() {
    const char* home = std::getenv("USERPROFILE");
    if (home == nullptr || *home == '\0') {
        home = std::getenv("HOME");
    }
    return home == nullptr ? std::string() : std::string(home);
}

// The default is never the install directory: an installed bundle sits under
// Program Files (or /usr/OFX), which is read-only, so "press Save with no path"
// failed there. A user's own Documents folder is writable and is theirs.
std::string default_write_target(const std::string& name) {
    std::filesystem::path target = user_documents();
    target /= "Documents";
    target /= "ofx-plugin-assets";
    target /= name;
    return target.string();
}

bool ensure_parent(const std::string& path) {
    const std::filesystem::path parent = std::filesystem::path(path).parent_path();
    if (parent.empty()) {
        return false;
    }
    std::error_code error;
    std::filesystem::create_directories(parent, error);
    return !error;
}

// ---------------------------------------------------------------------------
// 4. A derived value is cached beside the pointer that owns its source (8.9)
// ---------------------------------------------------------------------------
// The library returns the same shared_ptr until the file changes, so holding that
// pointer makes it a safe key: the address cannot be reused by another file while
// this cache holds it. A by-path read stays uncached on purpose, so an edit made
// outside the plug-in shows up on the next frame.

class DerivedCache {
public:
    std::shared_ptr<const Asset> get(const std::shared_ptr<const Asset>& source) {
        if (source && source == source_) {
            return cached_;
        }
        source_ = source;
        ++builds_;
        std::vector<double> normalised = source ? source->points : std::vector<double>();
        for (double& point : normalised) {
            point = point < -1.0 ? -1.0 : (point > 1.0 ? 1.0 : point);
        }
        cached_ = std::make_shared<const Asset>(Asset{"normalised", normalised});
        return cached_;
    }
    int builds() const { return builds_; }

private:
    std::shared_ptr<const Asset> source_;
    std::shared_ptr<const Asset> cached_;
    int builds_ = 0;
};

// ---------------------------------------------------------------------------
// 5. An overlay drag clamps to the descriptor's range (8.11)
// ---------------------------------------------------------------------------
// The draggable box clamped to -1..2 while the parameters advertise -1..1, so a
// drag past the frame edge stored a value the parameter forbids and the host
// snapped it back on the next draw. The clamp takes the descriptor's numbers.

double clamp_to_range(double value, double minimum, double maximum) {
    if (value < minimum) {
        return minimum;
    }
    if (value > maximum) {
        return maximum;
    }
    return value;
}

}  // namespace patterns

namespace {

int failures = 0;
int checks = 0;

void check(const char* name, bool condition, const std::string& detail = "") {
    ++checks;
    if (condition) {
        std::printf("  ok   %s\n", name);
        std::fflush(stdout);
        return;
    }
    ++failures;
    std::printf("  FAIL %s%s%s\n", name, detail.empty() ? "" : ": ", detail.c_str());
    std::fflush(stdout);
}

}  // namespace

int main() {
    using namespace patterns;

    // 1. The menu.
    {
        Descriptors descriptors;
        descriptors.add_string("selection");
        descriptors.add_string("status");
        descriptors.add_choice("mode", {"fast"});
        descriptors.freeze();
        // A choice param, not a string: the refusal has to come from the freeze, not
        // from the name not being a menu.
        const bool grew = descriptors.add_option("mode", "from the folder");
        check("choice menu is frozen after describe", !grew && descriptors.frozen(),
              "add_option after freeze returned true");
        check("the frozen menu keeps its own options",
              descriptors.spec("mode").options.size() == 1,
              "the menu grew after describe: " +
                  std::to_string(descriptors.spec("mode").options.size()) + " option(s)");
    }

    // 2. The listing travels in Status, not in the menu.
    {
        Instance instance;
        instance.descriptors.add_string("selection");
        instance.descriptors.add_string("status");
        instance.descriptors.freeze();
        const bool wrote = publish_listing(instance, "a.ofxasset, b.ofxasset");
        check("the listing travels in the status field",
              wrote && instance.status == "a.ofxasset, b.ofxasset" &&
                  instance.writes.size() == 1,
              "status was not published");
    }

    // 3. A failed render writes no parameter and no pixel.
    {
        Instance instance;
        instance.descriptors.add_string("selection");
        instance.descriptors.freeze();
        std::vector<float> destination(16 * 16 * 4, 1234.5f);
        std::string why;
        const bool ok = render(instance, reinterpret_cast<const unsigned char*>("oops"), 4,
                               destination.data(), 16, 16, 4, why);
        check("a failed render writes no parameter", !ok && instance.writes.empty(),
              why + "; writes " + std::to_string(instance.writes.size()));
        bool untouched = true;
        for (const float value : destination) {
            untouched = untouched && value == 1234.5f;
        }
        check("a failed render leaves the destination untouched", !ok && untouched && !why.empty(),
              why);
        const bool write_during_render = [&] {
            instance.rendering = true;
            const bool allowed = write_param(instance, "selection", "x");
            instance.rendering = false;
            return allowed;
        }();
        check("a render cannot write a parameter at all", !write_during_render,
              "write_param during a render was accepted");
    }

    // 4. The per-user write target.
    {
        const std::string target = default_write_target("saved.ofxasset");
        const std::string home = user_documents();
        const bool per_user = !home.empty() && target.rfind(home, 0) == 0 &&
                              target.find("Documents") != std::string::npos;
        // The install folder is the failure this rule exists for: Program Files on
        // Windows, /usr/OFX on Linux. The default must not land in either.
        const bool not_install = target.find("Program Files") == std::string::npos &&
                                 target.find("/OFX/") == std::string::npos &&
                                 target.find(R"(\OFX\)") == std::string::npos;
        check("the default write target is per-user and outside the install folder",
              per_user && not_install, target);
        const bool created = ensure_parent(target);
        std::error_code error;
        const bool exists = std::filesystem::is_directory(
            std::filesystem::path(target).parent_path(), error);
        check("the default write target's folder is created first", created && exists, target);
        std::filesystem::remove_all(std::filesystem::path(target).parent_path(), error);
    }

    // 5. The pointer-keyed cache.
    {
        DerivedCache cache;
        auto source = std::make_shared<const Asset>(Asset{"source", {0.5, 2.0, -3.0}});
        const auto first = cache.get(source);
        const auto second = cache.get(source);
        check("a derived value is reused for the same source pointer",
              first == second && cache.builds() == 1,
              "builds " + std::to_string(cache.builds()));
        auto other = std::make_shared<const Asset>(Asset{"other", {0.1}});
        const auto third = cache.get(other);
        check("a new source pointer rebuilds the derived value",
              third != first && cache.builds() == 2 && third->points.size() == 1,
              "builds " + std::to_string(cache.builds()));
    }

    // 6. The reader, fuzzed.
    {
        Asset asset{"valid", {0.25, -0.5, 1.0}};
        const std::string text = write_asset(asset);
        Asset parsed;
        std::string why;
        const bool accepted = read_asset(reinterpret_cast<const unsigned char*>(text.data()),
                                         text.size(), parsed, why);
        check("the reader accepts a valid asset",
              accepted && parsed.points.size() == 3 && parsed.points[1] == -0.5, why);

        bool truncations_refused = true;
        for (std::size_t cut = 1; cut <= 4; ++cut) {
            const std::size_t size = text.size() * cut / 5;
            Asset truncated;
            std::string reason;
            truncations_refused = truncations_refused &&
                                  !read_asset(reinterpret_cast<const unsigned char*>(text.data()),
                                              size, truncated, reason);
        }
        check("the reader refuses truncated assets", truncations_refused,
              "a truncation was accepted");

        // A deterministic sample set: half of them carry the magic, so the sample
        // reaches the parser instead of stopping at the first byte.
        std::uint32_t state = 0x12345678u;
        bool random_refused = true;
        for (int sample = 0; sample < 64; ++sample) {
            std::string bytes;
            if (sample % 2 == 0) {
                bytes = "ofxasset 1\n";
            }
            for (int index = 0; index < 24; ++index) {
                state = state * 1664525u + 1013904223u;
                bytes.push_back(static_cast<char>((state >> 16) & 0xff));
            }
            Asset refused;
            std::string reason;
            random_refused = random_refused &&
                             !read_asset(reinterpret_cast<const unsigned char*>(bytes.data()),
                                         bytes.size(), refused, reason);
        }
        check("the reader refuses random bytes", random_refused, "a random sample was accepted");

        Asset trailing;
        std::string reason;
        const std::string padded = text + "x";
        check("the reader refuses trailing bytes",
              !read_asset(reinterpret_cast<const unsigned char*>(padded.data()), padded.size(),
                          trailing, reason),
              reason);
    }

    // 7. The overlay clamp.
    {
        double minimum = -1.0;
        double maximum = 1.0;
        Descriptors descriptors;
        descriptors.add_double("left", -1.0, 1.0);
        minimum = descriptors.spec("left").minimum;
        maximum = descriptors.spec("left").maximum;
        const double past_left = clamp_to_range(-2000.0, minimum, maximum);
        const double past_right = clamp_to_range(2000.0, minimum, maximum);
        const double inside = clamp_to_range(0.25, minimum, maximum);
        check("a drag clamps to the descriptor range",
              past_left == -1.0 && past_right == 1.0 && inside == 0.25,
              std::to_string(past_left) + " " + std::to_string(past_right) + " " +
                  std::to_string(inside));
    }

    if (failures != 0) {
        std::printf("patterns: %d checks, %d failed\n", checks, failures);
        return 1;
    }
    std::printf("patterns: %d checks, 0 failed\n", checks);
    return 0;
}
