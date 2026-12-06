// SPDX-License-Identifier: BSD-3-Clause
//
// OpenCL C generated from GainMaths.h, rather than a second hand-written copy
// of the same multiply. The two sources are built once and kept for the life of
// the process; the runtime hashes the same text it compiles into the cache.
#pragma once

#include <string>

namespace ocl {

const std::string& gainKernelSource();
const std::string& gainImageKernelSource();

} // namespace ocl
