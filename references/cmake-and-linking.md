# CMake, linking, flags and the toolchain

The one command, the artifact contract, every compile-level requirement with file:line evidence, and the toolchain traps.

<!-- BUILD_PLAYBOOK.md lines 21-293 -->
<!-- BUILD_PLAYBOOK.md lines 362-476 -->
<!-- ARCHITECTURE_AND_CUDA_PIPELINE.md lines 561-629 -->
<!-- BUILD_PLAYBOOK.md lines 1-20 -->
## 1. The command

```bash
templates/minimal-ofx/build.sh
```

It does four things: fetch the pinned headers when they are missing, configure,
compile, and then verify the artifact. From a tree with no `.ofx-ref/` and no
`build/`, the complete first run is:

```
[1/4] OpenFX headers missing at /tmp/refclean3/.ofx-ref; fetching OFX_Release_1.5.1
      fetched OFX_Release_1.5.1
[2/4] configuring (Release)
[3/4] compiling
[4/4] verifying /tmp/refclean3/templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle/Contents/Linux-x86-64/ReferenceGain.ofx
/tmp/refclean3/templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle/Contents/Linux-x86-64/ReferenceGain.ofx: ELF 64-bit LSB shared object, x86-64, version 1 (SYSV), dynamically linked, BuildID[sha1]=48815822e8203ce86f4ff34f0a253417eff859c9, not stripped
  exports        : OfxGetNumberOfPlugins OfxGetPlugin
  dynamic symbols: 2 defined in total
  undefined OFX  : none (all host access goes through fetchSuite at runtime)
  RPATH/RUNPATH  : none
  dlopen         : OfxGetNumberOfPlugins() = 1
  pluginApi      : OfxImageEffectPluginAPI (v1)
  identifier     : com.ofxplugindeveloper.referencegain
  version        : 1.0
  setHost        : present
  mainEntry      : present

OK: .../ReferenceGain.ofx
```

Requirements: CMake ≥ 3.21, a C++17 compiler, `nm`/`readelf`/`file` (binutils),
`python3` for the registration check, and `git` plus network access **only on the
first run**. For an offline build or an existing checkout:

```bash
OFX_SOURCE_DIR=/path/to/openfx templates/minimal-ofx/build.sh
```

The deeper check, which drives the whole host protocol through a fake host, is
[`templates/minimal-ofx/test/run-tests.sh`](../templates/minimal-ofx/test/run-tests.sh)
— 110 checks, exit 0 [V]:

```
ok 60 - OfxGetPlugin(0) returns a plug-in
ok 69 - kOfxActionLoad
ok 70 - kOfxActionDescribe
ok 71 - kOfxImageEffectActionDescribeInContext(OfxImageEffectContextFilter)
ok 79 - kOfxImageEffectActionRender
ok 101 - render rejects a byte image
ok 102 - baseline render before the rejected window
ok 103 - render rejects a window outside the source bounds
ok 104 - destination is unchanged after the rejected render
ok 105 - baseline render inside the destination bounds
ok 106 - render rejects a window outside the destination bounds
ok 107 - destination is unchanged after the rejected render
ok 109 - kOfxActionUnload
contract_test: 110 checks, 0 failed
```

---

## 2. What the artifact must be

| Requirement | How it was checked | Result | Label |
|---|---|---|---|
| An ELF shared object (`DYN`), not an executable or a static archive | `file`, `readelf -h` | `ELF 64-bit LSB shared object, x86-64` | [V] |
| Named `<Name>.ofx` — no `lib` prefix, `.ofx` suffix | produced path | `ReferenceGain.ofx` | [V] |
| No `SONAME` — it is a module, not a library anything links against | `readelf -d` | absent | [V] |
| Exactly two defined dynamic symbols, both entry points | `nm -D --defined-only` | `OfxGetNumberOfPlugins`, `OfxGetPlugin` — nothing else | [V] |
| **No** `OfxSetHost` export | `nm -D --defined-only \| grep OfxSetHost` | 0 hits (see §4) | [V] |
| No undefined `Ofx*`/`OFX*` symbols — host access is runtime `fetchSuite` | `nm -D -u` | none | [V] |
| No `RPATH`/`RUNPATH` pointing at the build machine | `readelf -d` | none | [V] |
| `dlopen` succeeds; `OfxGetNumberOfPlugins()` returns 1; `OfxGetPlugin(0)` returns `pluginApi = "OfxImageEffectPluginAPI"`, `apiVersion = 1`, the expected identifier, non-null `setHost` and `mainEntry` | `build.sh` step 4 (`ctypes`) | all pass | [V] |
| Bundle directory layout `Contents/Linux-x86-64/<Name>.ofx` | produced path | as above | [V] |
| The same layout on Windows (`Contents/Win64/`) and macOS (`Contents/MacOS/`) | — | — | [I] |

The `BuildID` is identical for the same input built in two different directories
(`/tmp/refclean3` and the working tree): the build is reproducible here because
nothing embeds the source path in the output [V].

---

**Every MSVC flag on a target that also compiles CUDA needs the language guard.**
`target_compile_options(tgt PRIVATE /W3)` reaches the `.cu` as well, and nvcc
answers `A single input file is required for a non-link phase` - a message about
nothing that is in the file. Write `$<$<COMPILE_LANGUAGE:CXX>:/W3>` and the flag
stops at the C++ sources (**[V]**, the ONNX template's warning level; **[B]** for
the nvcc message). No target in this repository mixes the two today, so the
unguarded form would pass every test here and fail in the first project that adds
a kernel to a template with a warning level.

**Warnings are errors on the sources this repository owns, and nowhere else.**
Every template lists its own translation units in `OFXPLUGIN_OWN_SOURCES` and
gives exactly those `/W4;/WX` - `-Wall;-Wextra;-Werror` for GCC and Clang -
behind `OFXPLUGIN_WARNINGS_AS_ERRORS` (default `ON`). The block sits in
`CMakeLists.txt` §2.1 of each template, above the target's include directories.

Measured before it was switched on (2026-11-30, `/W4` and no `/WX` on the five
templates): **12 warning lines, 11 distinct sites, every one of them C4996 on
`std::getenv`** - 0 in `minimal-ofx`, 3 in OpenCL, 2 in Vulkan, 3 in ONNX, 3 in
CUDA. They are gone because the reads moved into `src/Environment.h`, whose
`env::Value()` answers a `std::string` (`_dupenv_s` on MSVC, `getenv`
elsewhere), not because the warning was disabled: `_CRT_SECURE_NO_WARNINGS`
would have hidden the `strcpy` it exists for. After the change all five build at
`/W4 /WX` with no warning from a template source, and every suite reports the
counts it reported before the flags (`124`, `168`, `124`, `124`, `154` per
profile). **[V]**, [`warnings-as-errors.log`](../evidence/2026-11-30-windows/warnings-as-errors.log).

Three things that decided the shape:

- **Per source, not per target.** The same target compiles the vendored Support
  library, and `/WX` on the target fails the build the first time the SDK gains
  an unreferenced parameter - a defect no commit here can fix. The SDK, ORT and
  Vulkan include directories are marked `SYSTEM` for the same reason; their
  C4100/C4456/C4996 stay warnings.
- **Plain flags, not the language guard.** `set_source_files_properties(…
  COMPILE_OPTIONS "$<$<COMPILE_LANGUAGE:CXX>:/W4;/WX>")` is the form the section
  above needs for a `.cu` in the same target, and the Visual Studio generator
  dropped it without a word: the project file carried no `Level4`, so the build
  was green because nothing had been applied. `"/W4;/WX"` reaches the per-file
  `<WarningLevel>`, and that file is the check, not the colour of the build.
- **What it does not reach.** `Kernel.cu` is nvcc's and keeps nvcc's diagnostics,
  and the test targets (`execution_mode_test`, `opencl_path_test`,
  `vulkan_mode_test`, `ai_pipeline_test`, the suites) are separate targets with
  their own rules. The GCC/Clang branch is **[U]** on this machine - no Linux,
  no container, and the WSL distribution is registered without its disk - so
  `.github/workflows/linux.yml`, which builds five of the six (the generator is
  Windows-only there), is where that half is measured first.

## 3. Compile-level requirements, with evidence

### 3.1 Two include directories, not three

```
.ofx-ref/include          ofxCore.h, ofxImageEffect.h, ofxGPURender.h, ...
.ofx-ref/Support/include  ofxsImageEffect.h, ofxsProcessing.h, ...
```

Both the plug-in translation unit and every Support library translation unit
compile with just those two (`g++ -fsyntax-only -I include -I Support/include` on
`Plugin.cpp` and on `Support/Library/ofxsImageEffect.cpp`: exit 0) [V]. Several
projects also pass `Support/Library`; it is harmless, and unnecessary for these
translation units [V].

### 3.2 `OFX::ImageProcessor` is not in `ofxsImageEffect.h`

The first build of the reference plug-in failed with:

```
Plugin.cpp:35:53: error: expected class-name before '{' token
   35 | class RefGainProcessor : public OFX::ImageProcessor {
```

`ImageProcessor` is declared in `ofxsProcessing.h:28`
(`class ImageProcessor : public OFX::MultiThread::Processor`), and
`ofxsImageEffect.h` does not include it. Including only `ofxsImageEffect.h` gives
you the effect classes but not the processor [V — that is the compiler error
above].

### 3.3 The Support library is compiled **into** the module

`Support/Library` contains 8 translation units [V: `ls … | wc -l`]:
`ofxsCore.cpp`, `ofxsImageEffect.cpp`, `ofxsInteract.cpp`, `ofxsLog.cpp`,
`ofxsMultiThread.cpp`, `ofxsParams.cpp`, `ofxsProperty.cpp`,
`ofxsPropertyValidation.cpp`.

They are compiled into the module rather than linked as a shared library. Two
reasons, one verified and one inferred:

- [V] the entry points are ordinary functions in `ofxsImageEffect.cpp`; whatever
  provides that file provides the exports.
- [I] a shared Support library would be a second copy of the same C++ types in
  the host process for every plug-in that used it, and its symbol visibility
  would be outside your control. One static copy per plug-in, hidden, is the
  shape the Support library is written for.

### 3.4 `-fPIC` is mandatory

Compiling a Support object without it and linking it as a shared object fails:

```
relocation R_X86_64_PC32 against symbol `_ZN3OFX9Exception5SuiteD1Ev'
can not be used when making a shared object; recompile with -fPIC
final link failed: bad value
```

[V — reproduced with `ofxsCore.cpp`.] In CMake this is
`POSITION_INDEPENDENT_CODE ON`; the resulting command line contains `-fPIC`
(verified in `build/compile_commands.json`).

### 3.5 `-fvisibility=hidden`, and what it buys

Same sources, same flags, one difference — hidden vs default visibility:

| Build | `nm -D --defined-only`, `T` symbols |
|---|---|
| default visibility | **647** |
| `-fvisibility=hidden -fvisibility-inlines-hidden` | **2** |

[V — both builds were run; the 647-export build lists every `OFX::GroupParam`,
`OFX::Int2DParam`, … constructor.] Every plug-in in a host process carries its own
copy of those symbols; with default visibility the dynamic loader may bind one
plug-in's `OFX::PropertySet` to another's. The symptom is a crash that appears
only when a second plug-in is installed.

That is not enough on its own: visibility attributes do not reach **weak template
instantiations**. With `-fvisibility=hidden -fvisibility-inlines-hidden` the same
artifact still exported five weak helpers (`std::vector<OFX::ContextEnum>`'s
`_M_realloc_insert`, two `std::_Rb_tree` lookups, …) — 7 defined dynamic symbols
instead of 2 [V]. The reference plug-in therefore also pins the export list with a
linker version script, [`templates/minimal-ofx/exports.map`](../templates/minimal-ofx/exports.map)
(`-Wl,--version-script=…`, GNU ld/gold/lld on Linux). After it: exactly 2 [V].
macOS (`-exported_symbols_list`) and Windows (`.def`) have equivalents [I].

The two survivors are re-exported explicitly by the Support library:

```cpp
// ofxsImageEffect.cpp:17-18
# if __GNUC__ >= 4
#  define EXPORT __attribute__((visibility("default")))
```

`EXPORT` is applied at `ofxsImageEffect.cpp:3055` (`OfxGetNumberOfPlugins`) and
`:3066` (`OfxGetPlugin`) [V, header read and confirmed by `nm`].

### 3.6 The two entry points, and the third one that is not an export

`ofxCore.h` declares three functions:

| Declaration | Line | Exported by the Support library? |
|---|---|---|
| `OfxPlugin *OfxGetPlugin(int nth)` | `:558` | **yes** (`ofxsImageEffect.cpp:3066`) |
| `int OfxGetNumberOfPlugins(void)` | `:566` | **yes** (`ofxsImageEffect.cpp:3055`) |
| `OfxStatus OfxSetHost(const OfxHost *host)` | `:577` | **no — it is not defined anywhere in `Support/`** |

`ofxCore.h:569-576` explains why: the call was added in 2020, "not specified in
earlier implementation of the API", so "host must check if the plugin implemented
it and not assume symbol exists". The Support library does not implement it. The
host pointer reaches the plug-in through the `setHost` **field** of the
`OfxPlugin` struct (`ofxCore.h:136`), which Support fills in at
`ofxsImageEffect.cpp:3026`. A host that looks for `dlsym(handle, "OfxSetHost")`
gets NULL and must fall back to calling `plugin->setHost(&host)` [V for the
absence of the symbol; I for the host-side fallback, since no host is installed
here].

Exporting `OfxSetHost` yourself is therefore optional and legal: four lines that
call `OFX::Private::setHost(host)` reach the same place the struct field does.
This repository's templates do not, and that is a policy for these templates,
chosen so a leaked Support symbol cannot hide behind a legitimate one, not a
reading of the spec. The gate follows the spec rather than the policy: since
2026-11-30 `testkit/check-ofx-artifact.bat` and `templates/minimal-ofx/build.sh`,
and since 2026-12-05 `scripts/check-artifact.sh` and every template's
`build.sh`, accept two exports, or three when the third is `OfxSetHost`, and
print which set they found - three names that are not that set still fail, at
the name and not only at the count. The
POSIX branch was exercised with a stub `nm` on a machine without binutils
(**[V]** for the decision,
[`../evidence/2026-12-05-review/artifact/posix-stub.log`](../evidence/2026-12-05-review/artifact/posix-stub.log));
no real ELF bundle has run it here, because every bundle this machine builds is
PE (**[U]**). The POSIX check's `--selftest` exercises the export shapes and
the allowlist with neither tool (**[V]**, [`../evidence/2026-12-05-review/artifact/posix-selftest.log`](../evidence/2026-12-05-review/artifact/posix-selftest.log)),
and the Windows check's exercises the allowlist and the export shapes with no
tool (**[V]**, [`../evidence/2026-12-05-review/artifact/windows-selftest.log`](../evidence/2026-12-05-review/artifact/windows-selftest.log)).
`exports.map` is untouched, and the templates that do not define `OfxSetHost`
build exactly two
(**[V]** for the Windows gate, on a two-export DLL, a three-export DLL and a DLL
whose third name is a helper, [`third-export-gate.log`](../evidence/2026-11-30-windows/third-export-gate.log);
the ELF branch of `build.sh` is unrun here, because this machine has no `nm`, **[U]**).

#### OfxGetPlugin: the guard the configure generates

`OfxGetPlugin` is the one export whose body is wrong for a host that scans plug-ins.
`ofxsImageEffect.cpp:3066-3078` reports an out-of-range request with
`OFX::Log::error(nth >= numPlugs, ...)` and then indexes `OFX::ofxPlugs[nth]`
anyway: on this tree it answered with a non-null pointer for both `nth = 1` on a
one-plugin binary and `nth = -1`, while `ofxCore.h:558-566` requires NULL for an
index the binary does not have, and hosts do walk one past the count.

Every template therefore generates that one translation unit at configure time. The
glob that collects `Support/Library/*.cpp` leaves `ofxsImageEffect.cpp` out, and
CMake writes `${CMAKE_CURRENT_BINARY_DIR}/ofx-entry/ofxsImageEffect-guarded.cpp`
with a range check added after `init()`. The checkout stays byte-identical: a copy
that can be diffed is a different thing from an edit inside a dependency that
nobody reviews. The generation also refuses to run when the body it expects is not
there - if the needle (`EXPORT OfxPlugin* OfxGetPlugin(int nth)`, the brace, and
`  init();`) is missing, the configure stops with `OFXPLUGIN_ENTRY_GUARD: ... is not
the shape this guard was written against` instead of shipping an unchecked entry
point. The copy includes `ofxsSupportPrivate.h` from its own old directory, so the
generated file gets `${OFX_SOURCE_DIR}/Support/Library` on its include path.

`-DOFXPLUGIN_ENTRY_GUARD=OFF` compiles the library's own body and exists only to
show the contract test failing on the break it guards. `testkit/contract_main.cpp`
now asserts, in every run and right after the count, that `OfxGetPlugin(count)` and
`OfxGetPlugin(-1)` are NULL - the stubs under `testkit/negative-controls/` already
answer `nth == 0 ? &plugin : 0`, so the negative controls keep failing for their
own fault and not for this one. **[V]**: with the guard off, `minimal-ofx` stops at
`FAIL OfxGetPlugin(count) is NULL - one past the last plug-in: the module answered
with a pointer`; with the default, the five Windows runners print `124`, `168`,
`124`, `124` and `154` checks per profile, 0 failed, and the install runs `96`, `104`,
`100`, `96` and `90` ([`entry-guard.log`](../evidence/2026-11-30-windows/entry-guard.log)).
The ELF side is unrun here **[U]**: `ofxsImageEffect.cpp` is the same file, but this
machine's suites are the `.bat` ones.

### 3.7 Registration: one function, and it is required at link time

The plug-in defines exactly one hook:

```cpp
// ofxsImageEffect.h:1205-1209
namespace Plugin {
  /** @brief Plugin side function used to identify the plugin to the support library */
  void getPluginIDs(OFX::PluginFactoryArray &id);
};
```

The Support library calls it once, from `init()`
(`ofxsImageEffect.cpp:3039`), and turns each factory into an `OfxPlugin`:

```cpp
// ofxsImageEffect.cpp:3017-3028
ofxPlugin->pluginApi          = kOfxImageEffectPluginApi;
ofxPlugin->apiVersion         = 1;
ofxPlugin->pluginIdentifier   = factory->getID().c_str();
ofxPlugin->pluginVersionMajor = factory->getMajorVersion();
ofxPlugin->pluginVersionMinor = factory->getMinorVersion();
ofxPlugin->setHost            = OFX::Private::setHost;
ofxPlugin->mainEntry          = factory->getMainEntry();
```

Consequences you can rely on:

- The factory must have **static storage duration**: `getPluginIDs` runs once and
  the `OfxPlugin` structs point into it for the module's lifetime [I — from the
  code above; the reference plug-in uses a function-local `static`].
- Omitting `getPluginIDs` is a **link** error, not a runtime surprise, because
  `ofxsImageEffect.cpp` references it [I — from the reference to it at `:3039`].
- `pluginIdentifier` comes from the factory (`factory->getID()`), so the string in
  `OFX::PluginFactoryHelper<…>(id, major, minor)` is the identity the host stores
  in a project. Changing it orphans existing projects; the rule for the string is
  `ofxCore.h:106` (reverse domain, ASCII, no whitespace) [V for the
  plumbing; I for host-side project behaviour].

### 3.8 The API string and version are not yours to choose

```c
// ofxImageEffect.h:26, :30
#define kOfxImageEffectPluginApi "OfxImageEffectPluginAPI"
#define kOfxImageEffectPluginApiVersion 1
```

Support copies exactly those into the struct [V — `nm`/`dlopen` inspection of the
artifact reports `OfxImageEffectPluginAPI (v1)`]. This is a place where a
hand-written assertion is easy to get wrong: the natural guess
`"OfxImageEffectPlugin"` is a different string, and a host that validates
`pluginApi` will enumerate the plug-in and then refuse it [I for the host
refusal; the string itself is [V]].

### 3.9 C++ standard and ABI

- The build compiles as C++17 (`-std=c++17` in `compile_commands.json`) [V].
- Only C types and C structs cross the plug-in/host boundary; `std::string`,
  `std::vector` and the Support wrappers stay inside the module [I].
- Because of that, `-D_GLIBCXX_USE_CXX11_ABI` does not need to match the host
  [I]. It *does* matter for a third-party C++ runtime you call across the
  boundary (libtorch is the documented example — see
  [`ai-architectures-and-runtimes.md`](ai-architectures-and-runtimes.md) §1).
- Undefined `libstdc++`/`libc` symbols are expected and correct: the host process
  provides them. `nm -D -u` on the reference plug-in lists only GLIBC/GLIBCXX
  symbols [V].

### 3.10 RPATH: only when you ship a dependency

The reference plug-in needs nothing beyond libc/libstdc++, so it records no
`RPATH` or `RUNPATH` [V]. When you do bundle a runtime next to the `.ofx`, the
pattern is `$ORIGIN` — and `readelf -d` must not contain the build machine's path
[I for other libraries; V that `$ORIGIN` is what the ONNX template records].

## 4. Reusing the scaffold

**The bundle layout has one owner.** `cmake/OpenFXBundle.cmake` sets the architecture
directory, both module output properties with `$<1:...>`, `Contents/Resources/` and the
install side (`ofx_bundle_install_rule` for a template that installs into a prefix,
`ofx_bundle_copy_target` for the two that copy into the host's own folder). Every template
calls `ofx_bundle_layout(${PLUGIN_TARGET})` instead of writing those lines; before that,
six hand copies meant six places for the arch name to differ, and the generator template
already shipped a Windows build in `Contents/Linux-x86-64/`. `tools/check-bundles.py`
refuses a template that writes any of it again and installs and load-checks every built
bundle ([`bundle-path.log`](../evidence/2026-12-11-bundle/bundle-path.log)).

**A template finds it at any depth.** The CMakeLists.txt walks up from its own
directory until it sees `cmake/OpenFXBundle.cmake`, and `-DOFX_BUNDLE_MODULE=<path>`
overrides the search; when neither works the configure stops with a message naming
both. No template carries an absolute path or an assumed depth, so an emitted or
copied template works wherever it is written. `tools/check-bundles.py --depth-probe`
proves it for every delivered template: it copies each one to `x/y/<name>`, one
directory deeper than any template here, builds it there, and installs and
load-checks its bundle. ONNX is built too when `ONNXRUNTIME_ROOT` is set, and is
named `NOT RUN` when it is not
([`bundle-depth.log`](../evidence/2026-12-11-bundle/bundle-depth.log)).

1. Emit it from a spec: `python3 tools/new-template.py --spec tools/template-specs/saturate-ofx.json --out plugins/<youreffect>` writes the reference template's
   ~570 lines (build, test and the export list) with your identity in place of
   its own.
2. The spec sets `PLUGIN_TARGET` (the file name the host sees) and
   `kPluginIdentifier` in `src/Plugin.cpp`, plus the labels in `describe()`; the
   `SUFFIX ".ofx"` / `PREFIX ""` lines come from `cmake/OpenFXBundle.cmake` (§4)
   and need no edit. `--verify <spec>` rebuilds
   the emitted template, runs this template's ladder, and fails when the
   artifact's dynamic imports name a CUDA, OpenCL or Vulkan library, so a CPU-only
   plug-in cannot acquire a GPU dependency quietly.
3. Check the substituted identifier and labels against your own reverse-domain
   string before the first build: the generator refuses a file that still names
   the parent, not a spec that names the wrong company.
4. Keep the two `#include`s: `ofxsImageEffect.h` for the effect, and
   `ofxsProcessing.h` for `OFX::ImageProcessor` (§3.2).
5. Implement the pixel work in `multiThreadProcessImages`; add parameters in
   `describeInContext` and fetch them in the constructor.
6. Run `templates/minimal-ofx/build.sh`; if it fails, read the failing step — the
   script names the assertion, not just the symptom.
7. Replace the expectations in `test/run-tests.sh` (`--id`, `--param`, `--clip`)
   with yours; the contract harness stays shared.

For the host-side rules that a compile cannot check (streams, RoD/RoI, threads,
alpha), continue with
[`ofx-lifecycle-and-threads.md`](ofx-lifecycle-and-threads.md) and
[`checklists.md`](checklists.md).

---

## 5. Toolchain matrix: Windows in detail, other platforms where they differ

The Linux build is a compiler and CMake. The Windows build is a **three-way
match** between CUDA, MSVC and the generator, and each pair can fail on its own.
Two rows are not Windows-specific - the macOS rpath token and the architecture
directory - and they are here because they fail the same way: a name that
looks like a path in one toolchain and is a literal in another. Every row
below was reproduced on a machine with VS 2026 (MSVC 19.50) and VS 2022
Build Tools installed without the C++ workload **[B]** (2026‑11‑22 field test,
Windows 11, RTX 3060, CUDA 13.0.48, CMake 4.4.4; environment, logs and the
limits of that run are in
[`field-evidence.md`](field-evidence.md)).

| Pair | What breaks | Symptom | Fix |
|---|---|---|---|
| VS generator ↔ NVIDIA customisations | A `.cu` file needs NVIDIA's MSBuild `BuildCustomizations` for that exact VS version; CUDA 13.0 ships none for VS 2026 | `CMake Error … No CUDA toolset found.` | Use Ninja and call `vcvars64.bat` first; `build.bat` probes `…\BuildCustomizations\CUDA *.props` and falls back automatically |
| nvcc ↔ MSVC | `cuda\include\crt\host_config.h` rejects compilers newer than the toolkit knows | `fatal error C1189: -- unsupported Microsoft Visual Studio version!` | the toolset is pinned by the build, not worked around: `build.bat` and `test\run-tests.bat` pick the newest `14.4x` under `…\VC\Tools\MSVC` and hand it to `vcvars64 -vcvars_ver`, and the CUDA build uses Ninja because a Visual Studio generator cannot be told to take an older toolset - `-T version=14.44.35207` is rejected as an invalid specification and `-DCMAKE_VS_PLATFORM_TOOLSET_VERSION` leaves CMake with no C++ compiler (both measured). `CMakeLists.txt` refuses a Visual Studio configure with MSVC > 14.44 at configure time instead of letting nvcc invite `-allow-unsupported-compiler`; the retry with that flag is gone from the harness, because it produced a binary from a compiler the toolkit was never tested against |
| generator ↔ output property | `MODULE` targets use `RUNTIME_OUTPUT_DIRECTORY` under MSVC multi-config and `LIBRARY_OUTPUT_DIRECTORY` under Ninja | build succeeds, `.ofx` lands in `Contents\Linux-x86-64\` (or `Win64\Release\`) and no host scans it | set both properties to the same `$<1:…>`-wrapped arch directory, chosen from `WIN32`/`APPLE` |
| macOS ↔ rpath token and runtime file name | `$ORIGIN` is an ELF token dyld treats as a literal directory, and `libonnxruntime.so.1` is a Linux SONAME | the bundle builds, the Mac host cannot resolve the runtime, and the build says nothing | `INSTALL_RPATH "@loader_path"` on `APPLE` and `$ORIGIN` on other UNIX; copy the resolved `libonnxruntime.<ver>.dylib` under its own name (its install name is `@rpath/…`) |
| generator ↔ cached build tree | the second run may pick a different generator than the cache records | `Error: generator … Does not match the generator used previously` | reuse `CMAKE_GENERATOR:INTERNAL` from `build\CMakeCache.txt`, refuse loudly when that generator cannot build CUDA |
| binutils ↔ Git for Windows | `build.sh` proves the artifact with `nm -D` and `readelf -d`; Git Bash ships neither, and the build succeeded before failing at `nm: command not found` | `line 67: nm: command not found`, exit 127, after a correct link | when `nm`/`readelf` are missing, call `testkit/check-ofx-artifact.bat` (dumpbin, cuobjdump) and print that the dynamic-symbol count and RPATH probes do not apply to PE |
| CUDA toolkit ↔ discovery | an installer updates `PATH` for new shells only, and `CUDA_PATH` is often unset in the shell that builds; a hardcoded series (`\v12.9`) then misses a machine that has 13.0 installed | `nvcc not found` on a machine with a toolkit, and a CPU-only build unless `CPU_ONLY` was absent | scan `%ProgramFiles%\NVIDIA GPU Computing Toolkit\CUDA\v*` newest-first (`dir /b /ad /o-n`) and take the first with `bin\nvcc.exe`; verified here with five series installed and none of them on `PATH` |
| CUDA ↔ architecture list | `enable_language(CUDA)` caches nvcc's default; a second configure sees a defined variable | `-- CUDA architectures: 75`, one `--generate-code`, SASS only for Volta | record nvcc's default once, and only on a configure that saw no user `CMAKE_CUDA_ARCHITECTURES`; treat a differing value as a user choice. On a tree with no record, tell a `-D` value from `enable_language()`'s by the cache entry's type (`UNINITIALIZED` vs `STRING`) |
| CUDA 13 ↔ runtime import | the Windows image does not import `cudart64_*.dll` even with device code present | `dumpbin /dependents` lists no CUDA DLL | say "device code present, runtime resolved at load"; never print the import you expected |
| ONNX Runtime ↔ import library | the Windows package keeps headers in `include\`, the import library in `lib\onnxruntime.lib` and the DLL in `bin\onnxruntime.dll` | the build succeeds, the bundle carries a file named `onnxruntime.dll` that the loader rejects, and the plug-in fails at load | on Windows do **not** link the `.lib`: compile with `ORT_API_MANUAL_INIT`, copy the DLL as `onnxruntime-ofx.dll` and load it by full path (`onnx-and-tensorrt.md` §1); Linux/macOS link as usual. The template fails the configure when the DLL is missing |
| host runtime ↔ bundled runtime | Windows resolves an import by base name, and the host's directory comes first: Resolve 21 ships `onnxruntime.dll` 1.13, Windows ML ships one in `System32` | `render` access-violates; the minidump names the host's `onnxruntime.dll` and not the bundle's | private file name + `ORT_API_MANUAL_INIT` + `LoadLibraryExW` from the module directory; a bound import cannot be overridden by copying a file beside the `.ofx` |
| `vswhere` ↔ `for /f` | a `for /f` backtick command whose first **and** last characters are quotes loses both before `cmd /c` runs it, so the program path is split at its first space | `Der Befehl "C:\Program" ist entweder falsch geschrieben oder konnte nicht gefunden werden.` — then the checker reports `dumpbin not found` and every `build.bat` aborts after a correct build | end the command with an unquoted argument (`-property installationPath`) and locate the tool with a `for /d` glob; never pass a quoted `-find` pattern there |
| platform ↔ architecture directory | the directory name is part of the contract: `Linux-x86-64`, `Linux-aarch64`, `MacOS`, `Win64` | an ARM Linux build links, reports success and lands in `Contents/Linux-x86-64`, which no host scans | derive the directory from `WIN32`/`APPLE`/`CMAKE_SYSTEM_PROCESSOR` once, and set both output properties to it |
| `find` ↔ Git-for-Windows | Git Bash puts its own `usr\bin` ahead of `System32`, and `find.exe` exists in both. The legacy `find /c /v ""` idiom used to count lines is parsed by **GNU** find, which reads `/c` as a path | thousands of `find: '/c/…': Permission denied` lines and a build that appears to hang *after* a correct link; measured on the CUDA template | count with `set /a` in a `for /f` loop, or call `%SystemRoot%\System32\find.exe` by full path. `findstr`, `where`, `dumpbin` and `cuobjdump` have no MSYS namesake and are safe |
| `dumpbin` ↔ export-row regex | the file-header line `00000000 characteristics` matches a loose `[0-9A-Fa-f]*` RVA group, because `c` is a hex digit | `FAIL: dumpbin reports 3 exported names, expected 2` on a DLL with exactly two | match the eight-digit RVA column explicitly (`[0-9A-Fa-f]` repeated eight times), never `[0-9A-Fa-f]*` |
| `--cuda` ↔ CPU-only build | `build.bat` asked the checker for cubins even when it had just built the CPU path, and `cuobjdump`'s "does not contain device code" info line counted as a cubin | the CPU-only build printed `device code: 1 cubin(s)` about a binary with no device code, and passed only because of it | pass `--cuda` only when a CUDA path was compiled, and count only lines that name a `.cubin` |

**Artifact check, Windows side.** `nm -D`, `readelf` and `dlopen` have direct
equivalents, and `testkit/check-ofx-artifact.bat` runs them so the claim is a
measurement:

```
dumpbin /exports    <Name>.ofx   # exactly OfxGetNumberOfPlugins + OfxGetPlugin
dumpbin /dependents <Name>.ofx   # what the loader must find
cuobjdump -lelf     <Name>.ofx   # cubins for every architecture in the list
```

All three `build.bat` scripts call it with `--strict` after the build, and the
checker resolves the tools itself: `dumpbin` from `PATH`, `%VCToolsInstallDir%`,
the newest `VC\Tools\MSVC\*` under vswhere's `-property installationPath`, or the
`Program Files\Microsoft Visual Studio\<year>` layout,
`cuobjdump` from `PATH`, `%CUDA_PATH%`, `%CUDA_HOME%` or the toolkit roots. That
lookup is not optional: a Visual Studio generator build never calls `vcvars64`,
so neither tool is on `PATH` there, and trusting `PATH` turned the artifact check
into a printed skip in exactly the branch most people use. With `--strict` a
missing tool fails the build (exit 3); standalone use without the flag keeps the
named skip. From the field test: 2 exports, 7 cubins
`sm_75`…`sm_120`, and no CUDA runtime import **[B]**
([`field-evidence.md`](field-evidence.md) §3).

Since 2026-12-05 both checks also read the load-time dependencies against an
allowlist rather than print them: `onnxruntime*`, `cudart64_*`, `nvinfer*`,
`cublas*`, `cudnn*` and `cufft*` join KERNEL32, MSVCP140, VCRUNTIME140, the
`api-ms-win-*` stubs and UCRTBASE on Windows, and libc, libm, libpthread,
libdl, librt, libgcc_s, libstdc++, ld-linux, libcudart.so.*, libonnxruntime.so.*
and `$ORIGIN/...` on ELF; any other dependency fails at its name. The Windows
half ran on the five built bundles (**[V]**,
[`../evidence/2026-12-05-review/artifact/windows-dependents.log`](../evidence/2026-12-05-review/artifact/windows-dependents.log));
the POSIX half was exercised with a stub `readelf` (**[V]**,
[`../evidence/2026-12-05-review/artifact/posix-stub.log`](../evidence/2026-12-05-review/artifact/posix-stub.log))
and no real ELF bundle has run it here (**[U]**).

**One command for this template's suites on Windows.**
`templates\minimal-cuda-ofx\test\run-tests.bat Release` is the counterpart of
`test/run-tests.sh` on the platform where `g++`, `nm -D`, `readelf`, `dlopen` and
valgrind do not exist: the artifact check, `test/gpu-kernel-test.cu` executed on
the real GPU, and the contract harness through `LoadLibraryExW` **[V]** (Windows
11, RTX 3060 sm_86, CUDA 13.0.48, MSVC 19.44: 2 exports, 7 cubins, 28/28 kernel
cases, 136 contract checks). The CPU-emulated equivalence suite and memcheck stay
Linux-only, and the script says so rather than skipping them silently.

**Start the script with `.\build.bat`.** With `NoDefaultCurrentDirectoryInExePath=1`
set (a common policy), `cmd.exe` will not find a bare `build.bat` in the current
directory; the failure text says "misspelled or could not be found" and names
nothing else.

**The ONNX template is a bundle of two binaries.** `templates/onnx-inference-ofx/build.bat`
requires `ONNXRUNTIME_ROOT` with `include\onnxruntime_cxx_api.h` and
`bin\onnxruntime.dll` (the `.lib` is not linked on Windows); it asserts both the `.ofx` in
`Contents\Win64` and the private `onnxruntime-ofx.dll` beside it, then runs the
artifact check. That second assertion covers both ways to ship a bundle that
cannot work: an import library renamed to `.dll`, and the old `onnxruntime.dll`
name that a host's own runtime pre-empts even when the file is present. The Linux script has the equivalent check via `readelf -d` (`NEEDED libonnxruntime.so.1`). The `.ofx` here is also the one template whose
failure mode is *two* files, so the contract harness needs the bundle directory,
not just the `.ofx` path.

**One command for the ONNX template's suites.** `templates\onnx-inference-ofx\test\test.bat
Release` is the Windows counterpart of `test/run-tests.sh`: it validates
`ONNXRUNTIME_ROOT` (a raw NuGet extraction is accepted and normalised into
`build\_ort`), puts the runtime's `bin\` on `PATH`, builds unless the second
argument is `nobuild`, runs `ai_pipeline_test models` - and again from the bundle's
own `Contents\Win64` when that bundle ships the CUDA provider, which is the only
way the pipeline test reports a device session - then the contract harness
twice — exact golden, then the plug-in's own tiling at tolerance 0.02 — and ends
with the fixture list and `check-ofx-artifact.bat --strict`. It has run in this
checkout on Windows 11 since 2026-11-24 - green on the CPU runtime and on the
CUDA provider, both logs under `evidence/2026-11-25-windows/` - so it is **[V]**
now; the steps mirror the Linux script, and a failure there is as likely to be
this script as the plug-in.

**Getting ONNX Runtime onto the machine.** `tools/fetch-ort.ps1` fetches the
package the template's Windows runs use (`microsoft.ml.onnxruntime.gpu.windows`),
checks its SHA-256 against a hash pinned in the script, and unpacks `include\` and
`bin\` into a directory `ONNXRUNTIME_ROOT` can point at. An unpinned version is
refused, and so is a package whose hash does not match - the file is removed, so the
next run downloads it again. The header directory moved between versions (1.20.1 has
`build\native\include`, 1.32.0 `buildTransitive\native\include`), so the script
finds either and prints which one it used (**[V]**, three verdicts and the build the
extracted root produced in [`fetch-ort.log`](../evidence/2026-11-30-windows/fetch-ort.log)).

**What stays Linux-only.** The CPU-emulated kernel suite
(`test/kernel_equivalence.cpp`) calls `posix_memalign`, which MSVC does not have,
and the shell suites need `g++`, `nm`, `readelf` and `valgrind`. On Windows the
real checks are the contract harness (`testkit/build-contract-test.bat`) and the
hardware harness (`test/gpu-kernel-test.cu`); the emulated suite is not ported,
so its evidence remains Linux-only.

**The Linux baseline is older than the machine you build on.** OFX 1.5.1 ships
binaries built against CentOS 7 for the vfx-2021 and vfx-2022 platform years, and
its own release notes say so in one line - "Restore older CentOS 7 builds for
vfx-2021 & 2022 compatibility", `.ofx-ref/release-notes.md` - which makes
CentOS 7's glibc 2.17 the floor the SDK itself targets (**[V]** for the note,
**[B]** for the platform-year mapping). A plug-in built in a current container
inherits that container's symbol versions: it links `memcpy@GLIBC_2.14` without
noticing and then fails to load where the host process runs on the older glibc,
with a `GLIBC_2.28 not found` error at load time, before any OFX code runs.
The check is a command, not a paragraph: `tools/check-glibc.sh --max <bound>
<bundle>` reads the version table of the `.ofx` and of every `.so` the bundle
ships, its `--selftest` proves the comparison fails on a bound one step too low,
and `./run-tests.sh` runs it over every bundle it just built.

**The bound is per bundle, because it belongs to what the bundle contains.**
A single floor for the whole repository was wrong in exactly one place, and the
gate stayed green while a hand-run check found it (2026-11-26):

| Bundle | Bound | What sets it |
| --- | --- | --- |
| `ReferenceGain.ofx` | 2.17 | built from this repository's sources, nothing prebuilt beside it |
| `MinimalCudaGain.ofx` | 2.17 | the same, plus a CUDA toolkit whose runtime does not raise the floor |
| `OnnxInference.ofx` | 2.32 | ships a prebuilt ONNX Runtime that needs 2.28, and the plug-in links 2.32 with this container's toolchain |

Measured on the three bundles built here: 2.14, 2.14, and 2.32/2.28
(`../evidence/2026-11-26-linux/check-glibc.log`). Measured again on all four in
the `linux` job's `suites` run of 2026-12-03 (run `47150621177`, job
`144410738079`): `max GLIBC_2.14` for the reference, CUDA and OpenCL bundles,
`GLIBC_2.32` for `OnnxInference.ofx` beside `GLIBC_2.28` for its shipped
`libonnxruntime.so.1` ([`suites.log`](../evidence/2026-12-03-linux/suites.log)).
That run is also where the inference template learned to pin `dladdr`: its first
POSIX build called `dladdr` and the gate answered `needs GLIBC_2.34, bound 2.32`,
because glibc 2.34 moved the function into `libc` under a 2.34 version. The numbers in the table are
the claims the gate enforces; `GLIBC_MAX_MINIMAL_OFX`, `GLIBC_MAX_MINIMAL_CUDA`
and `GLIBC_MAX_ONNX` override them when you target another platform, so a bound
can be tested rather than trusted. A bundle above its bound fails
`./run-tests.sh` — the same treatment a failing contract check gets — and the
`--selftest` above still runs, so the checker is shown failing before it is
credited with passing.

**The inference bundle's 2.32 is a decision, not an oversight** (2026-11-26).
It stays, and the requirement is stated where a host question starts, in
`../README.md`'s requirements table. Lowering it was the alternative and it costs
a container, not a flag: the plug-in inherits its symbol versions from the machine
that compiles it, so 2.28 would mean building this one template in a
`manylinux_2_28` image. 2.17 for this bundle is impossible by construction, since
the runtime shipped beside the plug-in needs 2.28 itself - the wheel for it is
tagged `manylinux_2_28` and `readelf` reports `GLIBC_2.28` on the bundled
`libonnxruntime.so.1` (`../evidence/2026-11-26-linux/check-glibc.log`). Between
the plug-in and its runtime the whole difference is **one symbol**:
`__libc_single_threaded`, which newer libstdc++ headers reference for the
`shared_ptr` refcount fast path and which glibc only defines from 2.32; nothing
in the template's source asks for it. A host on glibc 2.28-2.31 loads the runtime
and refuses the plug-in; below 2.28 it loads neither.

## 6. Toolchain notes that cause real failures

### OpenCL without a vendor SDK

The OpenCL path an OFX plug-in needs is smaller than the CUDA one: the host
creates the context and the command queue and hands the queue over in
`kOfxImageEffectPropOpenCLCommandQueue`, so a plug-in does not create a context
of its own. Images arrive either as a `cl_mem` in `kOfxImagePropData` (OpenCL
Buffers) or in `kOfxImageEffectPropOpenCLImage` (OpenCL Images). A plug-in
therefore does not link a vendor SDK - and `templates/minimal-opencl-ofx` does
not link `libOpenCL` either: `src/ClRuntime.cpp` resolves the handful of entry
points it needs with `dlopen`, so the module imports nothing but the C++ runtime.
Two dynamic symbols, no `NEEDED libOpenCL`, no RPATH, and a suite that renders
through a real queue ([`opencl-template.log`](../evidence/2026-11-26-linux/opencl-template.log)).

**The header contradicts itself about which property is which**, and the
contradiction is not a typo you can read through:

| Place | Says |
| --- | --- |
| `ofxGPURender.h:716-718` | "using OpenCL Images, the cl_mem ... `kOfxImageEffectPropOpenCLImage`"; "both `kOfxImageEffectPropOpenCLSupported` (Buffers) and `kOfxImageEffectPropOpenCLRenderSupported` (Images)" |
| `ofxGPURender.h:792-796` | "`kOfxImageEffectPropOpenCLSupported` (Images) and/or `kOfxImageEffectPropOpenCLRenderSupported` (Buffers)"; buffers keep `kOfxImagePropData` |
| `ofxsImageEffect.cpp:669-683` | `setSupportsOpenCLBuffersRender()` writes `kOfxImageEffectPropOpenCLRenderSupported`; `setSupportsOpenCLImagesRender()` writes `kOfxImageEffectPropOpenCLSupported` |

The Support library's two setters are the tie-breaker a plug-in can act on, and
they agree with the second paragraph. What is unambiguous either way is the data
property: buffers come through `kOfxImagePropData`, images through
`kOfxImageEffectPropOpenCLImage`. `templates/minimal-opencl-ofx` implements both
and advertises both, and at render time decides by the presence of
`kOfxImageEffectPropOpenCLImage` - the header's own rule for a plug-in that
supports both handovers. Buffers mode addresses a `cl_mem` through `rowBytes`;
Images mode addresses an `image2d_t` by coordinates and never sees a pitch, which
is why the rowBytes validation lives inside the Buffers branch. Its suite renders
the same frame through both handovers and gets the same pixels
([`opencl-images.log`](../evidence/2026-11-26-linux/opencl-images.log)).

**Which path runs, and how a run says so.** The first version left the whole
decision to the host: the render read `isEnabledOpenCLRender` and either took the
queue or fell through to the CPU loop, with the rule written in a comment. That is
the right rule and it was untestable - a machine with a device never ran the loop,
a machine without one never ran the kernel, and nothing asserted that the decision
reaches a user at all. The rule now lives in `src/PathDecision.h` as two pure
functions: `DecidePath()` asks whether the override forces the CPU, then whether
the host enabled OpenCL, and answers with the path *and* the sentence the plug-in
writes into a read-only `Device` parameter; `CheckHandover()` answers whether the
handover is usable (queue, bounds origin, both images carrying
`kOfxImageEffectPropOpenCLImage` or both carrying a `cl_mem`, and - in the Buffers
branch only - a row pitch that is a positive multiple of 4). A fault is an
**error**, not a demotion: the image is a `cl_mem`, so there is no CPU pixels to
fall back to, and the CPU loop would multiply the handle's bytes as floats.

`OFXPLUGIN_OPENCL_MODE` makes both halves of that reachable on a machine that has
a device. `cpu` is gate 0 - it also drops the two OpenCL claims in `describe()`,
because a host cannot hand a plug-in a `cl_mem` it never asked for, and a host that
does it anyway gets `kOfxStatErrUnsupported` with the reason in the label rather
than a frame of garbage. `opencl` (or `gpu`) asks for the device and is demoted
with a reason when the host did not enable OpenCL; anything else reads as auto and
the label names the unrecognised word, so a typo is visible instead of silently
doing nothing. Measured on the RTX 3060: the runner's forced-CPU contract run
renders one frame and asserts
`label parameter 'device' = "CPU - OFXPLUGIN_OPENCL_MODE=cpu was set"` (94 checks,
[`opencl-path-policy.log`](../evidence/2026-11-27-windows/opencl-path-policy.log)),
and `test/opencl_path_test` executes the gates with no device, no loader and no
SDK - 29 checks, the same shape as the other templates' policy tests
(**[V]**, [`opencl-path-policy.log`](../evidence/2026-11-27-windows/opencl-path-policy.log)).
The pitch check moved behind the handover branch while this was written: it used
to run before the Images branch was chosen, which refused a legal `image2d_t`
render over a field the render never reads.

Four more things that cost a run here:

- **`rowBytes` is not negative for an OpenCL buffer.** `ofxImageEffect.h`'s note
  on `kOfxImagePropRowBytes` allows a negative pitch "for CPU images only, not
  CUDA/Metal/OpenCL Buffers" (and not at all for OpenCL Images). A plug-in that
  walks such a buffer backwards reads the padding; the template refuses the
  render with `kOfxStatErrUnsupported` and its suite asserts the refusal.
- **`-ldl` on a glibc 2.34 host pins the module to 2.34.** `dlopen`/`dlsym`/
  `dlerror` moved into `libc` in 2.34 and the linker records the new version, so
  the OpenCL bundle asked for `GLIBC_2.34` while the other two bundles built here
  ask for `GLIBC_2.14` - and the gate's 2.17 floor failed it. The 2.2.5
  compatibility symbols are still in `libc`; `ClRuntime.cpp` names them with
  `__asm__(".symver dlopen,dlopen@GLIBC_2.2.5")` (and the same for `dlsym` and
  `dlerror`), and the bundle is back at a 2.14 maximum. Copy that block into any
  plug-in that links the dynamic loader - `dladdr` moved in the same release, and
  the inference template needed exactly that for its `ModuleDirectory()`
  (`__asm__(".symver dladdr,dladdr@GLIBC_2.2.5")`, 2026-12-03). Where the old
  version is not wanted at all, `dl_iterate_phdr` has been `GLIBC_2.2.5` since it
  existed and answers the same "which loaded object holds this address" question;
  the provider path in `ModelRunner.cpp` uses it for that reason.
- **The queue is the host's, and so is the readback.** The plug-in enqueues and
  returns; `ofxGPURender.h` says not to finish the queue. Nothing is observable
  until the host reads the buffer, which is why the harness owns the context, the
  queue and the readback - and why "the plug-in used the device" is a check
  (a seeded destination buffer) rather than an assumption.
- **A CPU device is enough to test the code path, not the performance.** PoCL 5.0
  gives an OpenCL 3.0 device on the CPU, so a kernel can be built, enqueued and
  read back here; anything about throughput needs a GPU and is not measured. The
  template's suite is 118 contract checks × 3 host profiles on the CPU path plus
  its own device checks - 22 on the PoCL CPU device this bullet records, 38 on an
  NVIDIA device ([testing-layers.md](testing-layers.md) §13) - 0 failed **[V]** for the
  path, **[U]** for every GPU number.

The one packaging trap that cost a run: Ubuntu puts PoCL's kernel headers
(`pocl_types.h`, `_kernel.h`, `opencl-c.h`) in `libpocl2-common`, not in
`libpocl2t64`. A tree unpacked by hand from `libpocl2t64` alone has the bitcode
and the compiler, and `clBuildProgram` still fails with
`.../share/pocl/include/pocl_types.h' file not found`. `apt install
pocl-opencl-icd` pulls the common package through `Depends:`; a `dpkg -x`
install has to name it.


### Vulkan without the SDK's import library

A Vulkan path in a plug-in looks like the OpenCL one above from the host's side
- it gets CPU images and nothing else - and unlike OpenCL there is no queue to
borrow: the plug-in creates the instance, the device and the queue itself
(`templates/minimal-vulkan-ofx`, which is the working version of this section).

What that costs at build time, and what it does not:

- **Headers are needed, the import library is not.** `vulkan_core.h` defines the
  structs and the `PFN_` types; every entry point is then resolved with
  `LoadLibraryW(L"vulkan-1.dll")` and `vkGetInstanceProcAddr`. A bundle built this
  way has no `vulkan-1.lib` in it and no Vulkan DLL beside it, so a machine without
  a driver fails inside `render()` with a reason the plug-in reports, not at
  `LoadLibrary` with error 126 (**[V]**, the template's artifact lists only
  `KERNEL32`, `MSVCP140`, `VCRUNTIME140*` and the CRT).
- **A shader compiler is a build dependency, not a run-time one.** `glslc` or
  `glslang` turns `shaders/gain.comp` into SPIR-V, and `cmake/spv-header.cmake`
  turns that into a header the module embeds - so there is no `.spv` in the bundle
  and no path to resolve at run time.
- **`find_package(Vulkan)` finds only a LunarG install.** The template takes
  `-DVULKAN_INCLUDE_DIR` and `-DVULKAN_SHADER_COMPILER` for exactly the case this
  machine is in (headers from Vulkan-Headers, `glslang` from its release zip), the
  same pair `Gyom03/rife-ofx` passes by hand for its NCNN backend (**[B]**).
- **Never destroy the device from a static destructor.** On Windows the host
  unloads the `.ofx` under the loader lock, and a destructor that calls into
  `vulkan-1.dll` there deadlocks: measured 2026-11-27, the contract suite hung at
  its unload stage until the engine became a process-lifetime object
  (`testing-layers.md` §13).
- **One host-visible buffer is the smallest correct arrangement**, and on a
  pointwise pass it is also the faster one: the frame is written and read through
  mapped memory, which on a discrete GPU is system RAM over PCIe, and a
  device-local buffer with a staging copy puts the same frame over PCIe twice.
  Measured on one RTX 3060 at 1920×1080 over 300 frames (three runs): **102.5
  to 106.7 ms/frame host-visible against 117.2 to 117.6 ms/frame device-local**,
  with the CPU copies 89-91 ms
  in both and the difference entirely in the two extra `vkCmdCopyBuffer` trips
  (**[V]**, [`../evidence/2026-11-27-windows/vulkan-300-frames.log`](../evidence/2026-11-27-windows/vulkan-300-frames.log),
  table and reasoning in [`vulkan-compute.md`](vulkan-compute.md) §3). Staging
  pays for itself when the frame stays resident across passes and the per-pixel
  work is large - not here, and not by assumption.

### `nvcc` flags

| Flag | Why |
| --- | --- |
| `-lineinfo` | Line mapping for Nsight Compute with minimal optimisation loss. Ship release builds with it. |
| `-G` | Full device debug. Disables most optimisation — debug builds only. |
| `--use_fast_math` | Off by default. Enables it changes results (denormals, `sin`/`cos` precision). A grading plugin should not silently change numerics. |
| `-Xptxas -v` | Register/spill report; check it when occupancy is bad. |
| `-arch=sm_XY` / CMake `CUDA_ARCHITECTURES` | Target list, see `packaging-and-install.md` §2. |

### PTX and first-launch cost

A binary that carries only PTX for the newest architecture JIT-compiles on first
use, which shows up as a multi-second stall when the user first applies the
effect. Ship SASS for the architectures you care about (`75;80;86;89;90;100;120`)
and PTX for the newest only.

### Static vs dynamic `cudart`

| | `cudart` (shared) | `cudart_static` |
| --- | --- | --- |
| Depends on runtime DLL/SO at load | Yes on Linux and older toolkits | No |
| CUDA context | Shared with the host | Per-plugin instance of the runtime |
| Failure mode | Missing/incompatible `libcudart` → plugin fails to load | Two runtimes in one process; undefined behaviour if they both manage the same allocations |
| Recommendation | Default | Only for closed deployment targets, and never alongside another dynamic-cudart plugin |

On **Windows with CUDA 13** the packaged runtime is a hybrid: a built template's
import table lists no `cudart64_*.dll` and uses `cudart_hybrid64.dll`, while the
device code is present and the module loads (**[B]**, `packaging-and-install.md` §2). "Depends at
load" is therefore a Linux/older-toolkit statement, not a universal one; check the
import list of the binary you ship.

The mismatch that bites: the host ships its own CUDA runtime version (Resolve
bundles one), your plugin links another, and the two disagree about the ABI of
`cudaPointerAttributes` or the primary context refcount. The visible symptom is
"plugin does not load" or a crash in `cuInit`. Keep the plugin's `cudart`
requirement at or below the version the host ships, and prefer the runtime
interface that has been stable for years.

### Windows specifics

- The `.ofx` is a DLL: `PREFIX ""`, `SUFFIX ".ofx"`.
- MSVC runtime must match across the CUDA host compiler and the C++ TUs
  (`/MD` Release, `/MDd` Debug). Mixing allocators across that boundary corrupts
  the heap, usually much later than the actual bug.
- Delay-loading (`/DELAYLOAD:cudart64_*.dll` + `delayimp.lib`) lets the plugin
  load on machines without CUDA and fail only when the GPU path is used — with a
  clean error instead of a load failure the host reports as "plugin broken".
- Do not install to `C:\Program Files\...` from the build; use
  `build.bat Release install` and let the user run it elevated.

### MSVC and agent-shell traps that cost build cycles

Four traps from an outside project's build of an ONNX-backed generator **[B]**.
None has a workaround worth having: each is a line of code to change, and the
compiler's text names something other than the line.

| Trap | Symptom | Fix |
| --- | --- | --- |
| `far` is a Windows macro (`windef.h`) | `error C2513: 'float': no variable declared before '='` inside geometry code that reads `float far = ...` | rename the variable (`dist`); the macro expands to nothing, so the declaration collapses into a stray `=` |
| `Ort::Value` has no default constructor | `error C2512: 'Ort::Value': no appropriate default constructor available`, reported out of `<xmemory>` when a `std::vector<Ort::Value>` is `resize()`d | `emplace_back(nullptr)` and assign by index, or `push_back` in order; the vector is sized once, never grown |
| `Ort::Session::Run` argument order | "no overloaded function could convert all the argument types" | `(options, in_names, in_values, in_count, out_names, out_values, out_count)` - the output **values** come before the output count, which is the pair most often swapped |
| `LoadLibraryExW` with a relative path and `LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR` | Win32 error 87 (`ERROR_INVALID_PARAMETER`) from a call that succeeds with an absolute path | call `GetFullPathNameW` first and pass that buffer; the provider loader in `onnx-and-tensorrt.md` §1 is where it bites |

Two of them have a second half that is not about the compiler:

- error 87 is what a **relative** path gives, not what a wrong flag gives - the
  same flags work on an absolute one. A `LoadLibrary` that fails while the file is
  visibly beside the module is a path bug, not a missing DLL.
- `GetModuleHandleExW` + `GetModuleFileNameW` (and `dladdr` on Linux and macOS)
  are how a bundled file is found without a host property;
  `packaging-and-install.md` §2 has the recipe, the lookup order and the UTF-16
  conversion.

**Three rules for the `.bat` scripts**, which follow from the traps above and from
the `find` and `dumpbin` rows in §5:

1. Name the artifact path in **one** variable at the top - target name, bundle
   stem and `Contents\<arch>` directory together - so renaming a plug-in is one
   line and the check cannot still look for the old file.
   `templates/minimal-ofx/build.bat` sets `PLUGIN_OFX` once and asserts `if not
   exist` against it before it calls the checker.
2. Call `%SystemRoot%\System32\findstr.exe` by full path and never `find`:
   Git-for-Windows' `usr\bin` shadows it, and `find /c "Ofx"` in a `.bat` walks
   all of `C:` and looks like a hang (§5 records it). `findstr` has no MSYS
   namesake; the full path costs nothing and survives a PATH policy.
3. `exit /b 1` when the artifact check fails, and pass `--strict` so a missing
   `dumpbin` is a failure rather than a printed skip (§5). A build that reports
   success without looking at the artifact is not a passing build.

### Linux specifics

- Shared objects must be PIC (`POSITION_INDEPENDENT_CODE ON`); CUDA objects too.
- `-fvisibility=hidden` plus explicit exports for the two mandated entry points
  (the Support library already marks them). Two plugins with default visibility
  will interpose each other's Support symbols **[I]**.
- The visibility flag has to reach the CUDA objects too. In CMake that is a
  **separate** target property, `CUDA_VISIBILITY_PRESET`: `CXX_VISIBILITY_PRESET`
  alone leaves every `extern "C"` launcher in `Kernel.cu` exported (measured on
  this template: 5 `T` symbols instead of 2) **[V]**.
- `libcudart.so.*` must be findable: either installed by the toolkit, or shipped
  next to the `.ofx` and found via `RPATH=$ORIGIN`. Shipping it is often the
  difference between "works on my machine" and "works on the colourist's".

### Vendor extension defines (`OFX_EXTENSIONS_*`)

The ASWF checkout this repository builds against contains no `OFX_EXTENSIONS_*`
macro at all (**[V]**: a recursive grep over `.ofx-ref` finds none). They arrive
with a vendor extension header - Natron's `ofxNatron.h` and Nuke's equivalent are
the common pair - and from that point the define is a build contract between two
things that compile separately: every translation unit that includes the
extension header, and the Support library the plug-in statically links.
`openfx-io` sets those defines in one place (`Makefile.master`) and warns that the
extension symbols exist only where they are set (**[B]**); the failure this side
of it is a plug-in whose `describe` is empty, or whose extension properties never
appear, with no error anywhere (**[I]**).

Two rules follow, and both are checkable in a build:

- Define the macro once, on the target (`target_compile_definitions`), never as a
  `#define` above an `#include` in one file, so every translation unit and the
  Support build see the same value.
- Assert the property you depend on - in `describe` or in a contract check -
  instead of assuming the header was compiled in: a missing define is silence,
  not a link error.

The Windows half of the same story is in `packaging-and-install.md` §2: visibility
is an ELF mechanism, so under MSVC the export set comes from `OfxExport` and
`-fvisibility=hidden` is a no-op.

---

## 7. Build playbook: from a clean checkout to a `.ofx` a host will load

Most build prose is written from headers. This file is written from a build.
[`templates/minimal-ofx/`](../templates/minimal-ofx/) is compiled by one command
from a tree that has no OFX headers and no build directory, and the command then
inspects the `.ofx` it produced instead of trusting the source.

Every claim below is labelled:

- **[V]** verified in this repository — the command was run and its output is
  quoted, on Linux x86-64 with GCC 13.3 and CMake 3.31.6.
- **[I]** inferred — from a header or from documented host behaviour, but not
  demonstrated by a build or a host here.

The headers are the repository's pinned checkout of
`AcademySoftwareFoundation/openfx` at tag `OFX_Release_1.5.1`; every `file:line`
below refers to that tree (`.ofx-ref/`, created by the build if absent).

**A tag is a name; the build records the commit behind it.** Each template's
`CMakeLists.txt` reads `git -C ${OFX_SOURCE_DIR} rev-parse HEAD` after the fetch,
prints `-- OpenFX SDK: <12 hex> from '<dir>'`, writes the same pair to
`<build>/openfx-sdk-commit.txt`, and - with `-DOFXPLUGIN_REQUIRE_SDK_COMMIT=ON` -
stops the configure when there is no `.git` to read (a release has to say which
headers it was built against; a build directory copied without its checkout is
exactly the case that option refuses). Without the option an unknown commit is a
status line, not an error, because an offline build from `OFX_SOURCE_DIR` may be a
header copy. Measured 2026-11-27: the five templates in the tree then configure and print
`ab779510b265` for `.ofx-ref`, the file holds `ab779510b265 <dir>`, and the same
configure against a header-only copy with the option on stops with
`OFXPLUGIN_REQUIRE_SDK_COMMIT=ON but ... has no .git to read a commit from`
(**[V]**). What this does not do: put the commit *inside* the `.ofx` - the report
lives in the build directory and the build log, so a shipper quotes it from there.
The whole inventory - which version is pinned in the tree, which the machine
supplies, which a run observed - is [`versions.md`](versions.md).

**A packaging build fails where a developer build warns.**
`-DOFXPLUGIN_REQUIRE_ALL=ON` turns each "the component this build asked for is not
here, carry on without it" into a configure error - the CUDA template's missing
`nvcc`, and in the inference template the missing `onnxruntime_providers_cuda`,
any import of it that would be copied (cuDNN, cuBLAS, cuFFT, cudart,
`onnxruntime_providers_shared`), a provider whose cuBLAS major disagrees with the
cuBLAS beside it, and a provider bundle with no NVIDIA licence text. Without it
those are warnings, which is what a machine without a toolkit needs: the same
switch in `openfx-io` is `OFX_IO_REQUIRE_ALL`, and the rule is the same - build
what is present, or stop when a group that was not switched off is missing.
`OFXPLUGIN_ENABLE_CUDA=OFF` and `OFXPLUGIN_BUNDLE_CUDA_PROVIDER=OFF` still build a
CPU-only bundle and say nothing, because a component nobody asked for is not
missing.

Measured both ways on 2026-11-27 (**[V]**,
[`../evidence/2026-11-27-windows/require-all.log`](../evidence/2026-11-27-windows/require-all.log)):
the CUDA template with `OFXPLUGIN_ENABLE_CUDA=ON` and CUDA removed from `PATH`
configures to completion with exit 0 and the warning
`OFXPLUGIN_ENABLE_CUDA=ON but no CUDA compiler was found`, and stops with exit 1
and `OFXPLUGIN_REQUIRE_ALL=ON: this build asked for the component ...` when the
option is on; the inference template against the CPU package with
`OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` does the same pair around
`no onnxruntime_providers_cuda was`. `.github/workflows/package.yml` sets the
option for the build that ships - the only caller that wants it on - and its
local replay is [`../evidence/2026-12-02-windows/packaging-job.log`](../evidence/2026-12-02-windows/packaging-job.log);
`run-tests.sh` keeps reporting `NOT VERIFIED` on a machine without a runtime,
because that is the developer loop. The workflow, and why the inference bundle
there is CPU-only by declaration, are in
[`packaging-and-install.md`](packaging-and-install.md) section 2.

---

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here
