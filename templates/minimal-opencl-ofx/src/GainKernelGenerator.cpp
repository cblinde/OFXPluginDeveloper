// SPDX-License-Identifier: BSD-3-Clause
#include "GainKernelGenerator.h"

#include "GainMaths.h"

#include <cstddef>
#include <cstring>
#include <string>

namespace ocl {
namespace {

void replaceAll(std::string* text, const char* token, const char* value)
{
    const std::size_t length = std::strlen(token);
    if (length == 0) return;
    std::size_t at = 0;
    while ((at = text->find(token, at)) != std::string::npos) {
        text->replace(at, length, value);
        at += std::strlen(value);
    }
}

/// One assignment, with the shared expression's placeholders replaced by the
/// operands this lowering uses.
std::string assignment(const char* expression, const char* pixel, const char* gain)
{
    std::string value = expression;
    replaceAll(&value, "value", pixel);
    replaceAll(&value, "gain", gain);
    return std::string(pixel) + " = " + value + ";";
}

std::string bufferKernel()
{
    const std::string colour = assignment(oclgain::gainmaths::colourExpression(),
                                          "pixel.xyz", "gain");
    const std::string alpha = assignment(oclgain::gainmaths::alphaExpression(),
                                         "pixel.w", "gain");
    std::string source = R"CLC(
__kernel void gain_rgba32f(__global const float* src,
                           __global float* dst,
                           const int width,
                           const int height,
                           const int offsetX,
                           const int offsetY,
                           const int pitchComponents,
                           const float gain)
{
    const int x = get_global_id(0);
    const int y = get_global_id(1);
    if (x >= width || y >= height) {
        return;
    }
    const int index = (offsetY + y) * pitchComponents + (offsetX + x) * 4;
    float4 pixel = vload4(0, src + index);
    // Generated from GainMaths.h: RGB only, and alpha is carried over
    // untouched, so a gain cannot change coverage.
)CLC";
    source += "    " + colour + "\n";
    source += "    " + alpha + "\n";
    source += R"CLC(    vstore4(pixel, 0, dst + index);
}
)CLC";
    return source;
}

std::string imageKernel()
{
    const std::string colour = assignment(oclgain::gainmaths::colourExpression(),
                                          "pixel.xyz", "gain.xyz");
    const std::string alpha = assignment(oclgain::gainmaths::alphaExpression(),
                                         "pixel.w", "gain");
    std::string source = R"CLC(
__constant sampler_t nearestClamp = CLK_NORMALIZED_COORDS_FALSE |
                                    CLK_ADDRESS_CLAMP_TO_EDGE |
                                    CLK_FILTER_NEAREST;

__kernel void gain_rgba32f_image(__read_only image2d_t src,
                                 __write_only image2d_t dst,
                                 const int width,
                                 const int height,
                                 const int offsetX,
                                 const int offsetY,
                                 const float4 gain)
{
    const int x = get_global_id(0);
    const int y = get_global_id(1);
    if (x >= width || y >= height) {
        return;
    }
    const int2 p = (int2)(offsetX + x, offsetY + y);
    float4 pixel = read_imagef(src, nearestClamp, p);
    // Generated from GainMaths.h. The host hands one gain per channel, so the
    // colour operands take the xyz part and alpha stays unscaled.
)CLC";
    source += "    " + colour + "\n";
    source += "    " + alpha + "\n";
    source += R"CLC(    write_imagef(dst, p, pixel);
}
)CLC";
    return source;
}

} // namespace

const std::string& gainKernelSource()
{
    static const std::string source = bufferKernel();
    return source;
}

const std::string& gainImageKernelSource()
{
    static const std::string source = imageKernel();
    return source;
}

} // namespace ocl
