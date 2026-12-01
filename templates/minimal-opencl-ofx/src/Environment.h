// SPDX-License-Identifier: BSD-3-Clause
//
// An environment variable, read once, into a string the caller owns.
//
// std::getenv returns a pointer into the CRT's environment block, and forwarding
// that pointer is wrong twice over: MSVC flags the call as deprecated under /W4
// (C4996), and the block it points into is rewritten by _putenv, so the pointer
// can dangle under a host that sets a variable while a render is in flight.
// _dupenv_s copies; this frees the copy and returns a std::string, so the value
// cannot outlive its storage.
//
// Every template here compiles its own sources with warnings as errors
// (references/cmake-and-linking.md section 2), which is why the read goes through
// this function rather than being silenced with _CRT_SECURE_NO_WARNINGS: that
// define would also hide a strcpy.
#pragma once

#include <cstdlib>
#include <string>

namespace oclgain {
namespace env {

inline std::string Value(const char* name)
{
#ifdef _MSC_VER
    char* copy = nullptr;
    std::size_t length = 0;
    if (::_dupenv_s(&copy, &length, name) != 0 || copy == nullptr) {
        return std::string();
    }
    std::string value(copy);
    std::free(copy);
    return value;
#else
    const char* value = std::getenv(name);
    return value == nullptr ? std::string() : std::string(value);
#endif
}

} // namespace env
} // namespace oclgain
