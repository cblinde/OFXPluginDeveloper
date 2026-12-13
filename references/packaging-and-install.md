# Packaging, bundle layout and install

Where the host looks on disk, the four architecture directories, RPATH, licence texts and the install step.

<!-- BUILD_PLAYBOOK.md lines 294-323 -->
<!-- SKILL.md lines 405-536 -->
## 1. What the host looks for on disk

`templates/minimal-ofx/build.sh` produces:

```
ReferenceGain.ofx.bundle/
  Contents/
    Linux-x86-64/
      ReferenceGain.ofx
    Resources/
```

[V for the produced tree.] The `Contents/<arch>` naming and the plugin-directory
search paths (`/usr/OFX/Plugins`, `C:\Program Files\Common Files\OFX\Plugins`,
`/Library/OFX/Plugins`) are host behaviour, not something the build can prove
here [I — see [`host-resolve.md`](host-resolve.md)].
`Resources/` is optional [I].

The bundle also carries obligations a build log cannot show. If it ships a
model, a font or a tokenizer table, the licence text for each belongs in
`Contents/Resources` beside it — "in the repository" is not "in the bundle".
Copy the ledger as a `POST_BUILD` step with
`${CMAKE_COMMAND} -E copy_if_different`, after the asset copies, and warn
(`message(WARNING)`) instead of failing when it is absent, so a source tree
without the ledger still builds. A field-tested detector shipped 385 MB of
AGPL-3.0 and research-only weights and had its notice file only in the
repository root **[B]**.

---

## 2. Where the build and packaging standards live

The layout a host scans, what ships beside the module, the run-time search for
a bundled file and the packaging build in CI are
[`packaging-standards.md`](packaging-standards.md) §1. The numbers of
the other sections here did not move, so `packaging-and-install.md` §3 and §4
still mean what they meant; this section is a pointer now.

---

## 3. The release manifest: every file, its hash and its licence

A bundle that loads is not a bundle whose download can be checked. `tools/bundle-manifest.py`
writes the list a release verification starts from - every file under the bundle
with its size and SHA-256 - and attaches the licence row each one answers to in
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md):

```bash
tools/bundle-manifest.py create NAME.ofx.bundle --out NAME.json --sums NAME.sha256
tools/bundle-manifest.py verify NAME.ofx.bundle --manifest NAME.json
tools/bundle-manifest.py --selftest
```

**Licences are rules, not a hand-written table.** A file that matches no rule is
an error, so a new runtime, a stray DLL or a model dropped into `Contents/Resources`
cannot enter a release without someone deciding what it is: `create` names the
file and exits 1. The rule's `notice` key has to exist as a row in
`THIRD_PARTY_NOTICES.md`, which is what makes the manifest point into the ledger
instead of keeping a second copy that can drift - remove the ONNX Runtime row and
`create` refuses the bundle that ships `onnxruntime-ofx.dll`. The rules today:
`.ofx` is this repository's BSD-3-Clause code with the OpenFX SDK compiled in,
`*onnxruntime*.dll`/`.so*`/`.dylib` and its `ONNXRuntime-LICENSE` are MIT beside the
module, and anything else is a question. The Linux name is not the Windows one:
`Contents/Linux-x86-64/libonnxruntime.so.1`, and the first CI run of the gate
failed on exactly that - `no licence rule, so its licence is a question nobody
answered` - which is the rule doing its job. The fix was a rule, not a whitelist
entry for that one path.

**It runs where the bundles are built.** `./run-tests.sh` creates and then verifies
a manifest for every bundle it produced, in a temporary directory - the bundle is
never modified, because the release artifact is what `package.yml` builds, not
what a developer run leaves - and `package.yml` writes `release-manifests/*.json`
and `*.sha256` beside the bundles it uploads. Measured on 2026-12-03 from the
Windows build tree **[[V]**](../evidence/2026-12-03-bundle-manifest/manifest.log):
`ReferenceGain` 1 file / 130 048 bytes, `MinimalCudaGain` 1 / 308 736,
`OpenCLGain` 1 / 151 552, `OnnxInference` 3 / 12 635 751 (the module, the runtime
and its licence), each `create`d and then `verify`d with `0` exit; a copied
`MinimalCudaGain` bundle with one `extra.dll` planted in `Contents/Win64` fails
`verify` with `Contents/Win64/extra.dll: present but not in the manifest` and exit
1, and the self-test's nine cases cover the same defects plus a manifest that
lost its licence column, a ledger missing the runtime's row, and the Linux
runtime's own file name being labelled.

**In CI it runs on the bundles the job just built.** The `suites` job of
`linux.yml` (run `47182637974`, job `144525839064`, on `e04cdc8`) prints the stage's
own lines: `ReferenceGain`, `MinimalCudaGain`, `OpenCLGain` and `OnnxInference`
each created and then verified, `1`, `1`, `1` and `3` file(s), and the self-test
`9 case(s), 0 failed` - including the planted `helper.dll` it must reject
([`manifest-ci.log`](../evidence/2026-12-03-bundle-manifest/manifest-ci.log)).
`package.yml` carries the same step for a release build and writes
`release-manifests/*.json` and `*.sha256` beside the uploaded bundles.

**What it does not prove.** That the plug-in works (the suites), that it is
complete for a host (the build's `OFXPLUGIN_REQUIRE_ALL` and the artifact check),
or that a hash matches what a user downloaded - only the downloader's own `verify`
run can say that. It also says nothing about a bundle's *contents* being the right
ones: a build that silently left out a component produces a manifest of what it
did build, which is why the completeness question stays with the build's switch.

## 4. Install, uninstall and the did-it-load check

A build folder is not a plugin folder, and a host that cannot load a plug-in usually
says nothing: Resolve skips a plug-in whose last load crashed or hung before the next
start, and Nuke loads every bundle in its default folder whether or not it was built
for Nuke (**[B]**, the folder table in `packaging-standards.md` and the blacklist in
`host-resolve.md`). `tools/ofx-install.py`
answers both halves - the copy into the folder a host scans, and the line that says
whether the module loads. Measured on 2026-12-11 against the reference bundle
([`install-check.log`](../evidence/2026-12-11-install/install-check.log)).

```bash
python3 tools/ofx-install.py install   build/bundle/ReferenceGain.ofx.bundle --into "C:/Program Files/Common Files/OFX/Plugins"
python3 tools/ofx-install.py check     --into "C:/Program Files/Common Files/OFX/Plugins"
python3 tools/ofx-install.py uninstall --into "C:/Program Files/Common Files/OFX/Plugins"
```

On Linux the default folder is `/usr/OFX/Plugins`, on macOS `/Library/OFX/Plugins`
[I - see `host-resolve.md`]; `--into` takes any folder, so a per-host folder such as
`/usr/OFX/Nuke` works the same way.

**`install` refuses what a host would not find.** It checks the rules of section 2
before it copies - the bundle ends in `.ofx.bundle`, `Contents/` exists, one
architecture directory from the list, the module's stem equals the bundle's - and
writes `.ofx-install.json` in the target folder with every file it copied. It goes
through a `.installing` directory and a rename, so a failed copy leaves the previous
bundle in place, and `--force` is required to replace one already there.

**A file staged into a bundle comes from a target that always runs.** A
`POST_BUILD` step hangs off one target, so it fires when that target relinks and not
when the staged file's content changes: a docs-only edit left a stale instructions
file inside a bundle and nothing noticed (**B**, section 8.6). Both staging steps in
`templates/onnx-inference-ofx/CMakeLists.txt` are `add_custom_target(... ALL)` with
`add_dependencies` on the plug-in now, and `tools/check-docs.py`'s
`check_staging_runs_always` refuses a `POST_BUILD` step that copies into a bundle.

**An upgrade mirrors the binary folder and merges the data folder.** `Contents/<arch>`
is exactly what the build produced, so a module the new bundle no longer ships must
not survive the install: the installed `Contents/<arch>` is replaced, not merged.
`Contents/Resources` is not the build's property - a user's converted assets live
there - so an upgrade copies the bundle's files over and keeps anything else,
printing `kept N file(s) in Contents/Resources that the bundle does not ship`. A
reinstall that only added and overwrote would leave a stale module installed
forever, which is the `robocopy /E` failure the third feedback pass reported
(**B**, [`SKILL_FEEDBACK.md`](../evidence/2026-12-10-feedback/SKILL_FEEDBACK.md)
section 8.7). Measured 2026-12-12: a corrupted installed module comes back as the
bundle's bytes and a user file in Resources survives, in one check
([`install-check.log`](../evidence/2026-12-12-installer-mirror/install-check.log)).

**`uninstall` removes exactly what the record lists**, not a guess from the bundle
name, and refuses with `nothing installed: no .ofx-install.json in <dir>` when the
folder was populated some other way - a folder it did not write to is a folder it
does not empty.

**`check` is the did-it-load diagnostic.** It reads the folder the way a host does:
each `*.ofx.bundle`, the architecture directory and the module stem, then it loads
the module and calls `OfxGetNumberOfPlugins` and `OfxGetPlugin` - the first two
entry points every host calls - and prints the identifiers it got back:

```
loaded ReferenceGain.ofx.bundle: 1 plug-in(s): com.ofxplugindeveloper.referencegain
NOT LOADED: nothing installed in ...: no *.ofx.bundle, so a host has nothing to scan
NOT LOADED: ReferenceGain.ofx.bundle: does not load: [WinError 193] %1 is not a valid Win32 application
```

The layout is also caught: `Contents/Win65/`, a module whose stem differs from the
bundle's, or no module at all each print `NOT LOADED:` with that reason and exit 1.
Every refusal is a line, which is the point - the state this replaces is a host that
shows nothing and a user with nothing to read.

`tools/check-install.py` is the harness, and `run-tests.sh` runs it: nine checks that
reject an emptied folder and a module that is not a library, pass a real install, a
load and an uninstall, and reinstall over an installed tree - a corrupted module
must come back as the bundle's bytes while a user file in `Contents/Resources`
stays. It reads the verbs from the tool's own usage line, so deleting `check` fails
the harness instead of leaving a green run.

**What none of this proves.** No host scanned that folder here. `check` says the
module loads and carries the API a host calls first; whether the host lists it is a
host run (`testkit/verify-bundle.bat` tiers 1 to 3). The default folders are host
behaviour, not something this repository can measure.

---

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here
