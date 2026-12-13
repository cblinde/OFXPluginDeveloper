# Feedback for the OFXPluginDeveloper skill

Skill: OFXPluginDeveloper
Skill version: not recorded in this project (the skill lives outside it)
Date: 2026-12-10
Built with it: `WordMosaic`, an OpenFX generator plug-in, from
`templates/minimal-ofx`.

The ground rules, the constant table and the build checks were accurate and
saved time. The items below are in order of what cost the most time. Each has
one suggested fix.

## 1. There is no generator example

Every template is a filter: a source clip, `isIdentity` that returns the source,
and a region of definition copied from the input. A generator differs in four
places that the skill never names, and WordMosaic needed all four:

- `addSupportedContext(eContextGenerator)` and **no** source clip;
- `getRegionOfDefinition` answers from the project format (or from a canvas
  parameter), because there is no input to copy;
- `isIdentity` is always false, so the "cheapest optimisation" in §4 Phase 0
  does not exist;
- the render must fill every pixel of the window; there is no source to fall
  back on.

**Fix:** add `templates/minimal-generator-ofx/`, a solid-colour generator built
on the filter template with those four changes marked, and a short
`references/generators.md` that lists them.

## 2. The contract harness looks filter-only, and that is the largest verification gap

`testkit/contract_main.cpp` drives `describe`, `createInstance`, `isIdentity`
and `render`, and the README talks about source and destination images. It is
not clear whether a generator, which has no source clip, can be driven through
it. WordMosaic could not tell, so it was verified with a private stub host that
calls the same entries and suites, plus a headless CLI. That works, but every
generator author has to write it again.

**Fix:** state in the testkit README whether a generator can run, with the exact
command line, or add a generator case with no source clip to the harness.

## 3. Row order is never stated, and it is easy to flip

OFX puts y1 at the bottom, and `getPixelAddress(x, y)` is
`data + (y - y1) * rowBytes`. A filter that copies row y to row y never
notices. A filter that builds a picture in its own top-down buffer, such as an
overlay, a warp or a composite of several inputs, flips it when it writes row 0
at y1. So does a generator that composes a layout. WordMosaic wrote row 0 of
its top-down frame at y1. Every word came out upside down. The mask was sampled
the same wrong way, so the two errors cancelled and the mask checks passed.
Coverage, containment and colour checks cannot see a vertical flip.

**Fix:** add a ground rule that row 0 of the plug-in's own buffer is the top,
show the two mappings (write top-down row r at `y2 - 1 - r`, read an input the
same way), and add a test that renders one asymmetric glyph, an L, and checks
that its foot is at the lower y.

## 4. Optional input clips and mask clips are undocumented

`ClipDescriptor::setIsMask` and `setOptional` are not covered, nor is what a host
does with an unconnected optional clip. Neither is the question that follows:
how to sample a mask image whose bounds and pixel format differ from the output.
For a generator this is the only way to get a custom shape, so it is not an edge
case.

**Fix:** document the pair with a mask clip example, including the rule for
mapping the mask's bounds and format into the output rectangle.

## 5. There is no pattern for caching a computed per-frame product

`references/performance-model.md` is about GPU bandwidth. A generator computes a
layout (or a mask, or a font atlas) that must survive scrubbing. The skill has no
guidance on keying such a cache, what belongs in the key, or the memory cost of
one entry per instance. The anti-pattern table says "no `cudaMalloc` in render"
but not "no unconditional rebuild in render".

**Fix:** add a caching section that says the key must hold exactly the inputs the
product depends on, that a key change must rebuild and an unchanged key must
not, and that a test host should count builds to prove reuse.

## 6. No asset-bundling recipe

§6 says fonts and licences belong in `Contents/Resources`, but there is no
example of a `POST_BUILD` copy, of finding the file at run time, or of a
fallback chain when the working directory is not the bundle.

**Fix:** give the module-address recipe: find the directory of the binary with
`GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, …)` and
`GetModuleFileNameW` on Windows, or `dladdr` on Linux and macOS, then append
`Contents/Resources/…`. Note that `kOfxPluginPropFilePath` is not set by every
host, so it cannot be the only anchor.

## 7. Multi-depth output is described, but only for filters

The depth table in §5 is correct and useful. What is missing is the write side:
a generator that advertises byte, short, half and float needs four conversion
paths, and the half-float conversion is easy to get wrong. WordMosaic had to
write all four for its stub checks.

**Fix:** show the four write paths in one snippet, with the half conversion in
it, or say plainly that the templates only ever write float.

## 8. Determinism across compilers is not mentioned

`<random>` distributions differ between MSVC and libstdc++, so a seed is not
portable. Any plug-in with a seed parameter needs its own generator. WordMosaic
wrote a splitmix64 generator for this reason.

**Fix:** add one ground rule: do not use `<random>` distributions for anything
the render must reproduce; use a small integer generator with fixed arithmetic.

## 9. OFX has no file parameter, and the skill does not say so

A font path, a LUT, a model: all of them arrive as a string parameter with a
bundled fallback. §3 Phase 3 lists parameter types but not this limitation, and
`StringParamDescriptor::setFilePathExists` is not mentioned.

**Fix:** add the limitation to the parameter section and mention
`setFilePathExists` as a hint for the host's file chooser only.

## 10. The Windows build scripts assume the template's own layout

`build.bat` and `testkit/check-ofx-artifact.bat` know the template's target name,
bundle name and test layout. Adapting them to a new plug-in is manual work, and
the failure mode is a build that reports success without checking the artifact.

One concrete trap found here: on a machine with Git Bash's `usr/bin` on `PATH`,
`find /c "Ofx"` in a `.bat` runs **Git's** `find`, which treats `/c` as the C:
drive and scans the whole disk. The build appeared to hang.

**Fix:** name the artifact with one variable at the top of each script, call
`%SystemRoot%\System32\findstr.exe` by full path, and stop the script when the
artifact check fails.

## 11. The mandatory git workflow assumes a repository

§11 says commit and push after every step. A project directory that is not a git
repository, like this one, has nowhere to push.

**Fix:** say "if the project is a repository" and keep the rest.

## What worked well

- The two-export rule, the version script and the entry-point guard were correct
  and directly reusable.
- The constant table in §5 (string vs int properties, `kOfxImagePropRowBytes`
  signed, `eBitDepthUByte`) was right every time it was used.
- The `minimal-ofx` CMake structure (Support glob, hidden visibility, bundle
  output directory, install rule) copied over with only the target name changed.
- The warning that `OFX::ImageProcessor` is not in `ofxsImageEffect.h` was
  correct.
