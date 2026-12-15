// SPDX-License-Identifier: BSD-3-Clause

#include "AiCore.h"

#include <algorithm>
#include <cstring>
#include <stdexcept>

namespace aiofx {
namespace {

constexpr int kComponents = 4; // RGBA float

inline const float* RowOf(const float* base, long long rowBytes, int y)
{
    // cppcheck-suppress invalidPointerCast
    return reinterpret_cast<const float*>(reinterpret_cast<const char*>(base) + rowBytes * y);
}

inline float* RowOf(float* base, long long rowBytes, int y)
{
    // cppcheck-suppress invalidPointerCast
    return reinterpret_cast<float*>(reinterpret_cast<char*>(base) + rowBytes * y);
}

} // namespace

void PackRGB(const float* rgba, long long rowBytes, int x0, int y0, int w, int h, float* planar,
             bool unpremultiply)
{
    const size_t plane = static_cast<size_t>(w) * static_cast<size_t>(h);
    for (int y = 0; y < h; ++y) {
        const float* row = RowOf(rgba, rowBytes, y0 + y) + static_cast<long long>(x0) * kComponents;
        for (int x = 0; x < w; ++x, row += kComponents) {
            const size_t i = static_cast<size_t>(y) * static_cast<size_t>(w) + static_cast<size_t>(x);
            const float alpha = row[3];
            // Straight colour out of a premultiplied frame. `A == 0` stays 0:
            // dividing there would invent colour that is not in the frame.
            const float scale = (unpremultiply && alpha > 0.0f) ? 1.0f / alpha : 1.0f;
            const float keep = (unpremultiply && alpha <= 0.0f) ? 0.0f : 1.0f;
            planar[i] = row[0] * scale * keep;
            planar[plane + i] = row[1] * scale * keep;
            planar[2 * plane + i] = row[2] * scale * keep;
        }
    }
}

// cppcheck-suppress constParameterPointer
// (false positive: this function writes RGB through `rgba` via RowOf)
void UnpackRGB(const float* planar, int w, int h, float* rgba, long long rowBytes, int x0, int y0,
               bool premultiply)
{
    const size_t plane = static_cast<size_t>(w) * static_cast<size_t>(h);
    for (int y = 0; y < h; ++y) {
        float* row = RowOf(rgba, rowBytes, y0 + y) + static_cast<long long>(x0) * kComponents;
        for (int x = 0; x < w; ++x, row += kComponents) {
            const size_t i = static_cast<size_t>(y) * static_cast<size_t>(w) + static_cast<size_t>(x);
            // The alpha in the destination was copied from the source before
            // this call, so it is the alpha to premultiply by.
            const float scale = premultiply ? row[3] : 1.0f;
            row[0] = planar[i] * scale;
            row[1] = planar[plane + i] * scale;
            row[2] = planar[2 * plane + i] * scale;
            // row[3] (alpha) is deliberately not touched.
        }
    }
}

std::vector<TileRect> PlanTiles(int width, int height, int tileSize)
{
    std::vector<TileRect> tiles;
    if (width <= 0 || height <= 0) {
        return tiles;
    }
    if (tileSize <= 0 || tileSize >= std::max(width, height)) {
        tiles.push_back(TileRect{ 0, 0, width, height });
        return tiles;
    }
    for (int y = 0; y < height; y += tileSize) {
        for (int x = 0; x < width; x += tileSize) {
            tiles.push_back(TileRect{ x, y, std::min(tileSize, width - x),
                                      std::min(tileSize, height - y) });
        }
    }
    return tiles;
}

TileRect Expand(const TileRect& r, int halo, int width, int height)
{
    const int x0 = std::max(0, r.x - halo);
    const int y0 = std::max(0, r.y - halo);
    const int x1 = std::min(width, r.x + r.w + halo);
    const int y1 = std::min(height, r.y + r.h + halo);
    return TileRect{ x0, y0, x1 - x0, y1 - y0 };
}

TileAccumulator::TileAccumulator(int width, int height, int channels)
    : _width(width > 0 ? width : 0)
    , _height(height > 0 ? height : 0)
    , _channels(channels > 0 ? channels : 0)
    , _acc(static_cast<size_t>(_width) * static_cast<size_t>(_height) *
               static_cast<size_t>(_channels), 0.0f)
{
}

void TileAccumulator::Add(const TileRect& data, const TileRect& core, const float* planar,
                          int channels)
{
    // The planes are sized by the constructor. Writing more channels than that
    // would index past them, which is how a four-channel model would corrupt
    // the heap instead of failing.
    if (channels != _channels) {
        throw std::invalid_argument(
            "TileAccumulator: Add() channel count differs from the constructor");
    }
    // Add() reads `planar` relative to `data` and writes the full-frame planes
    // at `core`. A core that does not lie inside both would read past the tile
    // buffer or write past the accumulator, so refuse it instead of trusting
    // the caller's halo arithmetic.
    if (core.x < data.x || core.y < data.y || core.w < 0 || core.h < 0 ||
        core.x + core.w > data.x + data.w || core.y + core.h > data.y + data.h ||
        core.x < 0 || core.y < 0 || core.x + core.w > _width || core.y + core.h > _height) {
        throw std::invalid_argument(
            "TileAccumulator: core rect must lie inside the data rect and the image");
    }
    const size_t dataPlane = static_cast<size_t>(data.w) * static_cast<size_t>(data.h);
    const size_t framePlane = static_cast<size_t>(_width) * static_cast<size_t>(_height);

    // Only the core rect is read out of `planar`: the tiles' data rects overlap
    // by the halo, but their cores do not, so each pixel is copied exactly once
    // and no weight is applied or divided out again.
    for (int y = core.y; y < core.y + core.h; ++y) {
        const int iy = y - data.y;
        for (int x = core.x; x < core.x + core.w; ++x) {
            const int ix = x - data.x;
            const size_t src = static_cast<size_t>(iy) * static_cast<size_t>(data.w) +
                               static_cast<size_t>(ix);
            const size_t dst = static_cast<size_t>(y) * static_cast<size_t>(_width) +
                               static_cast<size_t>(x);
            for (int c = 0; c < channels; ++c) {
                _acc[static_cast<size_t>(c) * framePlane + dst] =
                    planar[static_cast<size_t>(c) * dataPlane + src];
            }
        }
    }
}

void TileAccumulator::Resolve(float* planarOut) const
{
    std::copy(_acc.begin(), _acc.end(), planarOut);
}

void PackMaskFromAlpha(const float* rgba, long long rowBytes, int x0, int y0, int w, int h,
                       float* planar)
{
    for (int y = 0; y < h; ++y) {
        const float* row = RowOf(rgba, rowBytes, y0 + y) + 4 * static_cast<long long>(x0);
        for (int x = 0; x < w; ++x) {
            planar[static_cast<size_t>(y) * static_cast<size_t>(w) + static_cast<size_t>(x)] =
                1.0f - row[4 * x + 3];
        }
    }
}

namespace {

/// One model call for a rectangle of the frame: the image plane, plus the mask
/// plane when the model takes two. Kept in one place so the whole-frame and the
/// tiled path cannot disagree about what the second input is.
void RunRect(ModelRunner& runner, const float* rgba, int channels, int x0, int y0, int w, int h,
             long long rowBytes, float* out, bool unpremultiply, bool maskFromAlpha)
{
    // PackRGB writes exactly three planes. A model with another channel count is
    // refused here before a buffer is sized, not allowed to overflow channels < 3
    // or leave channels > 3 uninitialised.
    if (channels != 3) {
        throw std::invalid_argument("RunRect: the OFX packer produces RGB (3 channels), got " +
                                    std::to_string(channels));
    }
    const size_t elements = static_cast<size_t>(channels) * static_cast<size_t>(w) *
                            static_cast<size_t>(h);
    std::vector<float> image(elements);
    PackRGB(rgba, rowBytes, x0, y0, w, h, image.data(), unpremultiply);
    // The mask flag is a no-op unless the model really takes a second input; on a
    // one-input model the runner must be called with one plane.
    if (!maskFromAlpha || runner.InputCount() != 2) {
        runner.Run(image.data(), channels, h, w, out);
        return;
    }
    std::vector<float> mask(static_cast<size_t>(w) * static_cast<size_t>(h));
    PackMaskFromAlpha(rgba, rowBytes, x0, y0, w, h, mask.data());
    const float* planes[2] = { image.data(), mask.data() };
    runner.Run(std::vector<const float*>(planes, planes + 2), h, w, out);
}

} // namespace

void RunWhole(ModelRunner& runner, const float* rgba, int channels, int width, int height,
              long long rowBytes, float* planarOut, bool unpremultiply, bool maskFromAlpha,
              const AbortPoll& shouldAbort, const ProgressUpdate& progress)
{
    if (channels != 3) {
        throw std::invalid_argument("RunWhole: the OFX packer produces RGB (3 channels), got " +
                                    std::to_string(channels));
    }
    const size_t elements = static_cast<size_t>(channels) * static_cast<size_t>(width) *
                            static_cast<size_t>(height);
    if (elements == 0) {
        return;
    }
    if (shouldAbort && shouldAbort()) {
        throw RenderCancelled();
    }
    RunRect(runner, rgba, channels, 0, 0, width, height, rowBytes, planarOut, unpremultiply,
            maskFromAlpha);
    if (progress) {
        progress(1.0);
    }
}

void RunTiled(ModelRunner& runner, const float* rgba, int channels, int width, int height,
              long long rowBytes, const TiledOptions& opts, float* planarOut, bool unpremultiply,
              bool maskFromAlpha, const AbortPoll& shouldAbort, const ProgressUpdate& progress)
{
    // A negative halo does not mean "no context": Expand() would cut the data
    // rect below the core rect and Add() would read the tile buffer out of
    // bounds (ASan: SEGV in TileAccumulator::Add with halo = -1). The plug-in
    // clamps its parameter; clamp here too, because this function is the API.
    if (channels != 3) {
        throw std::invalid_argument("RunTiled: the OFX packer produces RGB (3 channels), got " +
                                    std::to_string(channels));
    }
    const int halo = std::max(0, opts.halo);

    const auto tiles = PlanTiles(width, height, opts.tileSize);
    if (tiles.empty()) {
        return;
    }
    if (tiles.size() == 1 && halo <= 0) {
        // Nothing to stitch and nothing to add: skip the copy through the
        // accumulator.
        if (shouldAbort && shouldAbort()) {
            throw RenderCancelled();
        }
        RunRect(runner, rgba, channels, 0, 0, width, height, rowBytes, planarOut, unpremultiply,
                maskFromAlpha);
        if (progress) {
            progress(1.0);
        }
        return;
    }

    TileAccumulator acc(width, height, channels);
    std::vector<float> out;
    const double total = static_cast<double>(tiles.size());
    for (size_t index = 0; index < tiles.size(); ++index) {
        if (shouldAbort && shouldAbort()) {
            throw RenderCancelled();
        }
        const TileRect& core = tiles[index];
        const TileRect data = Expand(core, halo, width, height);
        const size_t elements = static_cast<size_t>(channels) * static_cast<size_t>(data.w) *
                                static_cast<size_t>(data.h);
        out.resize(elements);
        RunRect(runner, rgba, channels, data.x, data.y, data.w, data.h, rowBytes, out.data(),
                unpremultiply, maskFromAlpha);
        acc.Add(data, core, out.data(), channels);
        if (progress) {
            progress(static_cast<double>(index + 1) / total);
        }
    }
    acc.Resolve(planarOut);
}

} // namespace aiofx
