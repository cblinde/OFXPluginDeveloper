// SPDX-License-Identifier: BSD-3-Clause
//
// The kernel names and the generated source.
//
// The source is not a literal in this header any more: GainKernelGenerator.cpp
// lowers GainMaths.h into both the buffer kernel and the image2d_t kernel, so the
// CPU loop and the OpenCL paths cannot silently disagree about the operation.
//
// Addressing is still the part that differs from a textbook kernel: the host hands
// over a cl_mem for the whole allocation and a row pitch in bytes, and the
// buffer's first row is the image's `bounds.y1`, not frame row 0. So the index is
// (offsetY + y) * pitch + (offsetX + x) * 4, in floats, where the offsets are
// the render window's origin relative to the buffer's first pixel. The row padding
// past `width` is never touched.

#pragma once

#include <string>

#include "GainKernelGenerator.h"

namespace ocl {

inline constexpr const char* kGainKernelName = "gain_rgba32f";

inline constexpr const char* kGainImageKernelName = "gain_rgba32f_image";

} // namespace ocl
