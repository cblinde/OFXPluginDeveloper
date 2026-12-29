# Autonomous plugin engineering: architecture and boundaries

This document describes the target pipeline from a user's effect description
to a verified host render, and how each proposed component extends what already
exists. It is a design document, not a claim that the pipeline works today.
Today's working parts are the factory runner (`tools/factory.py`), the template
generator (`tools/new-template.py`), the deterministic specification builder
(`tools/spec-builder.py`), the machine probe (`tools/probe-env.py`), the log
classifier (`tools/ofx.py diagnose`), the test layers
(`references/testing-layers.md`) and Resolve automation probes (`tests/resolve/`). Everything marked **planned** is open work in
[`improvement-backlog.md`](improvement-backlog.md).

**Labels:** **[V]** verified in this repository; **[I]** inferred from the tree;
**[B]** external evidence; **[U]** not verified.

## 1. Components

| Component | State | Existing anchor | Responsibility |
| --- | --- | --- | --- |
| Intent intake | partially exists as deterministic keyword intake **[V]**; a language model and dialogue are planned | `tools/spec-builder.py`, `tools/ofx.py` verbs as entry points | accept an effect description and constraints |
| Specification builder | exists as a deterministic parser plus JSON fixtures **[V]** | `tools/spec-builder.py`, `tools/factory-specs/*.json`, [`ai-plugin-factory.md`](ai-plugin-factory.md) | produce the structured JSON specification and list open questions |
| Architecture selector | exists as a deterministic keyword selector with a written decision record **[V]**; capability facts from `probe-env.py` are not yet read into the record | `decision.architecture` and `decision.rejected` in factory specs, `report.json` `architecture_decision` | choose and record CPU, CUDA, OpenCL, Vulkan, ONNX Runtime or TensorRT |
| Generator | exists for identity substitution; planned for new categories | `tools/new-template.py`, `templates/` | emit a plugin source tree from the selected template and spec |
| Factory runner | exists with gates and reports **[V]** | `tools/factory.py`, `tools/answer-store.py` | run specification through gates, write reports, stop on refusal |
| Host adapter | offline adapter exists with isolation and label gates **[V]**; real Resolve API wiring and host run remain planned **[U]** | `tests/resolve/adapter.py`, `tests/resolve/`, [`resolve-automation.md`](resolve-automation.md) | discover host, install bundle, prepare test project, insert effect, render, collect logs and frames |
| Validator | partially exists | `testkit/`, `tools/check-install.py`, `tools/check-fixtures.py`, golden tests | run source, binary, contract, device, host, visual and performance checks |
| Diagnosis | exists as a keyword classifier **[V]** | symptom tables in [`debugging-and-symptoms.md`](debugging-and-symptoms.md), `tools/ofx.py diagnose` | classify failures from preserved logs and environment facts |
| Repair loop | bounded single-file plan loop exists **[V]**; automatic patch generation is planned | `tools/repair-loop.py`, `tools/sandbox-run.py` | attempt narrow patches, rebuild, retest, record changes, stop on low confidence |
| Report writer | exists for factory reports; planned for end-to-end report | `tools/factory.py` reports, `tests/resolve/matrix.py` | write one machine-readable and human-readable engineering report |

## 2. Data flow

```text
 description
     |
     v
 [spec builder] --open questions--> user (ask only what blocks)
     |
     v
 specification.json  --->  [architecture selector] ---> decision-record.md
     |                                                       |
     +--------------------------+----------------------------+
                                v
                       [existing factory gates]
                                |
                       build bundle + report.json
                                |
                  +-------------+-------------+
                  v                           v
        [binary / contract checks]    [host adapter - Resolve first]
                  |                           |
                  |                    install in isolated dir
                  |                    open dedicated project
                  |                    insert, configure, render range
                  |                    collect logs + frames
                  |                           |
                  +-------------+-------------+
                                v
                       [validation report]
                        /      |       \
                       ok   failed    unverified
                        |      |
                        |   [diagnosis] -> class + reproduction
                        |          |
                        |   [bounded repair] -> patch log
                        |          |
                        +---- rebuild + retest loop
                                   |
                        final report: tested / not verified
```

Every arrow carries artifacts, not claims. The report records which components
ran, on which machine, at which version, and which checks were skipped.

## 3. Interfaces

The proposed interfaces are deliberately small and file-based so every stage can
be inspected and tested alone:

- **Specification JSON** - the existing factory specification shape
  (`id`, `title`, `template`, `requirements`, `decision`, `contract`, optional
  `host`). Extending it is additive; existing specs stay valid.
- **Open questions list** - a JSON array of `{field, question, blocking}`; a
  blocking question stops at G1 (`tools/factory.py`) instead of guessing.
- **Decision record** - Markdown or JSON naming the chosen architecture, the
  rejected alternatives with one reason each, and the capability facts behind
  the choice.
- **Build result** - the existing bundle path, `.ofx` path and report under the
  run directory.
- **Host adapter** - one Python module per host with the verbs `discover`,
  `version`, `install`, `prepare_project`, `insert`, `render`, `collect`,
  `cleanup`, each returning a structured result and leaving logs on disk.
- **Validation report** - JSON with one row per check: name, layer, command,
  result (`pass`, `fail`, `skip`, `not-run`), metric values, threshold, and the
  evidence path.
- **Diagnosis record** - failure category, failing check, environment facts,
  reproduction command, suspected cause and confidence.
- **Repair record** - patch list with file, reason and diff hash, attempt
  number, test rerun results and stop reason.

Machine-readable output is JSON; human output is a short summary followed by a
link to the full log, never a replacement for it.

## 4. Specification format

The natural-language request is translated into the fields the factory already
reads plus the fields an autonomous run needs:

| Field | Source | Missing behaviour |
| --- | --- | --- |
| plugin name and identifier | user or default from effect name | ask if identifier conflicts or is absent |
| category and OFX context | inferred from effect type | ask when filter vs generator is ambiguous |
| input and output clips | effect type | filter has source and output; generator has optional source |
| parameters, defaults, ranges | user request | ask when a key control is unnamed |
| pixel formats and bit depths | repository default RGBA float | state default; ask only if the effect needs another |
| processing architecture | decision selector | never silently choose GPU over CPU |
| GPU requirements and CPU fallback | request and machine probe | ask when GPU-only is requested without a device |
| temporal requirements | effect type | ask when neighbour frames could be needed |
| colour and alpha handling | host behaviour documents | state the host convention used |
| performance expectation | user | "not measured" when absent |
| target hosts and operating systems | user | default to the documented verified host, list the rest |
| dependencies | template and runtime checks | refuse an unlisted or unpinned dependency |
| acceptance criteria | user and template tests | include deterministic checks; never invent thresholds |

Ambiguity is recorded as a question, not filled with a guess. The factory's G1
already refuses a blank requirement or an open question; the spec builder feeds
that gate rather than bypassing it.

## 5. Generation pipeline

1. **Select a parent** - map the architecture and context to an existing
   template; new categories need a new template first.
2. **Emit identity** - use `tools/new-template.py` so the parent's name,
   identifier and identifiers are substituted and leftovers are refused.
3. **Apply the effect change** - a bounded patch to the pixel work and
   parameters, not a rewrite; keep the template's correctness layers.
4. **Run factory gates** - the ten gates and refusals in `tools/factory.py`
   remain the authority.
5. **Record** - spec, decision record, generator spec, patch log and report
   stay together under one run directory in `.validation/`.

New plugin categories (geometric transforms, compositing, temporal effects,
overlays, detection heads, optical flow and others) become templates with the
same tests first, then generator targets. A category with no template is
refused, not approximated. The transform category exists as
`templates/minimal-transform-ofx/`, the compositing category as
`templates/minimal-composite-ofx/` (one source clip with a constant-colour
blend) and the overlay category as `templates/minimal-overlay-ofx/` (a
pointwise crosshair); temporal, detection-head, optical-flow and Transition
context scaffolds remain open.

## 6. Host adapter

Start with DaVinci Resolve Studio; Natron, Nuke and SCRATCH follow with the
capabilities their own documents record. The adapter does not assume hosts are
equivalent: capability probing comes before any call, as in
[`host-detection-and-acceptance.md`](host-detection-and-acceptance.md).

Adapter rules:

- **Discovery and version checks** come from the host's executable, scripting
  API and product name; a running process is not proof of a usable seat.
- **Installation** goes to an isolated staging directory the adapter owns; the
  user's plug-in directories, projects and preferences are never modified or
  deleted.
- **Test project** is dedicated and created or opened by the adapter; its path
  is recorded.
- **Insertion, parameter setup and render** use only API calls the repository
  has verified on that host version or that are explicitly marked unverified.
- **Collection** preserves the host log, the rendered frames, the report JSON
  and the environment facts.
- **Cleanup** removes only what the adapter created and never touches user
  projects, plug-ins or settings.
- **Result labels** come from what happened: `host-loaded`, `host-rendered` and
  `host-verified` are distinct; a started host is not a render.

## 7. Validation strategy

The layer order and what each layer proves is owned by
[`autonomous-validation.md`](autonomous-validation.md); keep one owner for the
table. The short version: deterministic numeric checks are mandatory; visual
inspection is supplemental; a later layer cannot upgrade an earlier layer's
missing evidence; skipped checks stay `not-run` in the report.

## 8. Diagnosis and repair loop

Diagnosis classifies before it edits. Suggested categories follow the existing
documents: OFX life cycle, host integration, image memory, pitch and stride,
CUDA, GPU synchronisation, pixel format, colour management, alpha handling,
temporal processing, packaging, runtime dependencies and performance. The
diagnosis record names the failing check, preserves the original log, collects
environment facts and states a reproduction command where possible.

The repair loop is bounded and additive:

```text
build -> test -> fail -> classify -> propose patch -> rebuild -> retest
                 ^                                   |
                 +--------- max attempts (stop) -----+
```

Hard limits: keep regression tests, never edit a threshold to pass, never
refactor unrelated code, record every patch, stop when confidence is low, ask
approval for destructive or expensive actions (host install outside staging,
GPU-hours, downloads). The existing `tools/sandbox-run.py` shows the minimum
tree-change check; it is a worktree guard, not an operating-system security
boundary. `tools/repair-loop.py` implements the loop for narrow single-file
repairs from a JSON plan: it classifies first through the shared `ofx.py` rules,
records a SHA-256 per patch, uses realpath containment so symlinks cannot escape
the workspace or project, keeps protected test/threshold/fixture/held-out files
unchanged, stops at `--max-attempts`, requires `--approve` for
expensive/destructive or delete repairs, and writes a stop reason. It does not
generate patches itself. Evidence:
[`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log).

## 9. Security boundaries

Generated source, external dependencies and AI-proposed commands are untrusted
input. The design requires:

- isolated build and staging directories under the project or an approved
  scratch location, never the user's plug-in directory;
- pinned dependencies and checked hashes (the repository's NuGet and OpenFX
  fetch paths already pin versions; extend the allowlist in
  `tools/dependency-allowlist.json` for anything new);
- no execution of generated commands with unrestricted privileges by default;
  `tools/sandbox-run.py` refuses direct privileged launchers (`sudo`, `doas`,
  `pkexec`, `su`, `runas`, `gsudo`, PowerShell `-Verb RunAs`) with exit 4,
  prints a boundary statement and passes it in `OFX_SANDBOX_BOUNDARY`, and
  `tools/factory.py` writes a `boundary` block into `report.json` that marks an
  environment-declared sandbox as unverified (`attested: false`, with
  `isolation_source` naming the declaration) and records
  `privileged_execution_refused: null` for declared runs; a direct run records
  `isolated: false`. This is a worktree guard, not an OS or container boundary;
  a privileged child started indirectly by an allowed command is not contained;
- resource limits, process timeouts and crash isolation for builds and host
  runs;
- binary and runtime dependency inspection before install (`tools/check-runtime.py`,
  `tools/check-install.py`, `testkit/check-ofx-artifact.bat` and its POSIX
  twin);
- third-party licence checks before any reference code is used;
- a clear statement in every report of where the sandbox ends and real host or
  OS privileges begin.

A Git worktree that detects changes is not a security boundary. Real isolation
needs an OS-level mechanism or a dedicated machine; the report must say which
one ran.

## 10. What is not claimed

This document does not claim that natural-language specification, automatic
architecture selection, a reusable host adapter, visual diagnosis or autonomous
repair exist. It fixes the interfaces and boundaries so those additions extend
the factory and the evidence discipline instead of duplicating them.
