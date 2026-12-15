// SPDX-License-Identifier: BSD-3-Clause
//
// The parts of an inference plug-in that are not the model: turning an OFX
// image into a tensor, cutting it into tiles, and putting it back together.
//
// Everything here is free of ONNX Runtime types, so it is unit-testable without
// a model, a GPU or a host (see test/ai_pipeline_test.cpp).
//
// Terminology, because the two rects are what tiling bugs are made of:
//
//   data rect  the pixels actually handed to the model, = core + halo, clamped
//              to the image. The model's padding happens at the edge of THIS
//              rect, so its border pixels are the least trustworthy.
//   core rect  the pixels this tile is responsible for writing. It is data
//              inset by the halo, so every core pixel saw a full neighbourhood.

#ifndef AIOFX_AI_CORE_H
#define AIOFX_AI_CORE_H

#include <exception>
#include <functional>
#include <vector>

#include "ModelRunner.h"

namespace aiofx {

struct TileRect {
    int x = 0;
    int y = 0;
    int w = 0;
    int h = 0;
};

// ---------------------------------------------------------------------- packing
//
// OFX gives an interleaved RGBA float image with a signed row stride
// (kOfxImagePropRowBytes) and a render window that need not start at (0,0).
// Models want planar NCHW. These two functions are that translation, and they
// are where "it works in Resolve, shears in Nuke" bugs live.

/// rgba[x0..x0+w, y0..y0+h] -> planar [3][h][w], tightly packed.
/// `rowBytes` is bytes per row of `rgba` and may be negative.
///
/// `unpremultiply` divides RGB by the pixel's alpha first, leaving `A == 0` at
/// zero. A model trained on photographs expects straight colour, and feeding it
/// `RGB*A` teaches it that soft edges are dark; the artefact looks like a model
/// problem and is not one.
void PackRGB(const float* rgba, long long rowBytes, int x0, int y0, int w, int h, float* planar,
             bool unpremultiply = false);

/// `rgba[x0..x0+w, y0..y0+h]` -> one planar plane of `1 - alpha`, tightly packed:
/// the mask a two-input model expects. Not clamped to [0,1]: a host that hands
/// over an out-of-range alpha gets the mask its pixels imply rather than a
/// silently different picture.
void PackMaskFromAlpha(const float* rgba, long long rowBytes, int x0, int y0, int w, int h,
                       float* planar);

/// planar [3][w*h] -> rgba[x0..x0+w, y0..y0+h]; alpha is left untouched.
///
/// `premultiply` is the inverse of PackRGB's flag: the written RGB is multiplied
/// by the alpha already in `rgba`, so the frame leaves in the state the host
/// handed it over in.
void UnpackRGB(const float* planar, int w, int h, float* rgba, long long rowBytes, int x0, int y0,
               bool premultiply = false);

// ----------------------------------------------------------------------- tiling

/// Disjoint tiles covering the image. tileSize <= 0 means "one tile".
std::vector<TileRect> PlanTiles(int width, int height, int tileSize);

/// `r` grown by `halo` on every side, clamped to [0,width) x [0,height).
TileRect Expand(const TileRect& r, int halo, int width, int height);

/// Collects each tile's core into one full-frame plane per channel.
///
/// The cores are disjoint (`PlanTiles` covers the image once), so every pixel
/// is written exactly once and nothing is averaged: the halo in `RunTiled()`,
/// not a blend, is what makes neighbouring tiles agree. `channels` sizes the
/// planes; Add() must be given the same count.
class TileAccumulator
{
public:
    TileAccumulator(int width, int height, int channels);

    /// `planar` holds channels*data.w*data.h values for `data`; only the
    /// `core` rect is read. Throws std::invalid_argument when `core` does not
    /// lie inside `data` and the image, which is the case that would otherwise
    /// read or write out of bounds.
    void Add(const TileRect& data, const TileRect& core, const float* planar, int channels);

    /// Writes channels*width*height values; pixels no tile wrote are 0.
    void Resolve(float* planarOut) const;

private:
    int _width;
    int _height;
    int _channels;
    std::vector<float> _acc;
};

struct TiledOptions {
    /// Core tile size in pixels. <= 0 means "do not tile".
    int tileSize = 256;
    /// Pixels of context added on each side. Must be at least the model's
    /// receptive field radius: 1 for a single 3x3 convolution, more for a
    /// stack of them. Too small is a correctness bug, not a quality trade.
    /// Negative values are clamped to 0 by RunTiled().
    int halo = 8;
};

// -------------------------------------------------------------------- inference

/// Thrown when a host abort or a Cancel from progressUpdate stops the work.
/// Separate from std::invalid_argument so the OFX wrapper can tell a user stop
/// from a model failure and return kOfxStatFailed without an error message
/// (references/progress-and-abort.md §4).
struct RenderCancelled : std::exception {
    const char* what() const noexcept override { return "render cancelled"; }
};

/// Polled at a work boundary: true means stop (host abort or Cancel).
using AbortPoll = std::function<bool()>;
/// Called once per completed work unit with the fraction done, 0.0 to 1.0.
using ProgressUpdate = std::function<void(double)>;

/// One model evaluation over the whole frame. Fastest for small images and for
/// models whose memory use is bounded; the caller must know the image fits.
///
/// `maskFromAlpha` is for a two-input model (image plus a one-channel mask, the
/// LaMa shape): the second plane is `1 - alpha`, so an opaque frame is "nothing
/// to replace" and a transparent one is "all of it", which is the convention a
/// mask model is trained on. With a one-input model the flag is a no-op and the
/// runner is called with one plane. `shouldAbort` is polled before the model
/// call and `progress` is called after it, ending at 1.0; both are optional so
/// the pure pipeline tests stay host-free.
void RunWhole(ModelRunner& runner, const float* rgba, int channels, int width, int height,
              long long rowBytes, float* planarOut, bool unpremultiply = false,
              bool maskFromAlpha = false, const AbortPoll& shouldAbort = AbortPoll(),
              const ProgressUpdate& progress = ProgressUpdate());

/// Model evaluation over tiles of `opts.tileSize` with `opts.halo` context,
/// stitched back together: each tile writes its disjoint core, so nothing is
/// blended. It bounds the model's working set (one tile plus its halo); it does
/// not shrink the plug-in's own buffers. The accumulator holds one full-frame
/// plane per channel - 12 bytes/pixel at three channels, about 400 MB at 8K -
/// on top of the caller's output.
void RunTiled(ModelRunner& runner, const float* rgba, int channels, int width, int height,
              long long rowBytes, const TiledOptions& opts, float* planarOut,
              bool unpremultiply = false, bool maskFromAlpha = false,
              const AbortPoll& shouldAbort = AbortPoll(),
              const ProgressUpdate& progress = ProgressUpdate());

} // namespace aiofx

#endif // AIOFX_AI_CORE_H
