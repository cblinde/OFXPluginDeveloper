// SPDX-License-Identifier: BSD-3-Clause
//
// The gain maths, once.
//
// The CPU loop and the generated OpenCL C are two lowerings of the same
// description: three colour channels take the same operation and alpha is
// carried over. A change to the operation belongs here, not in a second kernel
// string - that is how the two paths would otherwise drift apart.
#pragma once

namespace oclgain {
namespace gainmaths {

constexpr int kComponents = 4;
constexpr int kColourChannels = 3;

enum class ColourOperation {
    Multiply,
};

constexpr ColourOperation kColourOperation = ColourOperation::Multiply;

/// The CPU lowering. The OpenCL generator switches on the same enum and emits
/// the matching expression.
inline float colour(float value, float gain)
{
    return kColourOperation == ColourOperation::Multiply ? value * gain : value;
}

/// Alpha is not a colour channel: the gain must leave coverage alone.
inline float alpha(float value)
{
    return value;
}

/// The expression the generator substitutes into its kernels. `value` and `gain`
/// are the placeholders the generator replaces with the OpenCL operands.
inline const char* colourExpression()
{
    return kColourOperation == ColourOperation::Multiply ? "value * gain" : "value";
}

inline const char* alphaExpression()
{
    return "value";
}

} // namespace gainmaths
} // namespace oclgain
