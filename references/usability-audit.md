# Usability audit: the first-time user journey

This audit looks at the repository as a new developer meets it: what is clear,
where the path stops, and what to change first. It separates what was checked
in the tree and on this machine from assumptions that still need a fresh
machine or a person. Labels: **[V]** verified here, **[I]** inferred from the
tree, **[B]** external evidence, **[U]** not verified.

## 1. Scope and method

Checked on 2026-12-29 by reading `README.md`, `SKILL.md`, `AGENTS.md`, the
templates, `tools/probe-env.py`, `tools/new-template.py`, `tools/factory.py`,
the CI workflows, the backlog and the reference index, and by running the
doctor probe and the first build on a clean clone. No fresh operating-system
install was performed. The first build was run from a clean clone on Windows 11
with the existing toolchain; the full working gate (`./run-tests.sh`) and a
commercial host install were not rerun for this audit.

Evidence logs:

- [`../evidence/2026-12-29-usability/audit.log`](../evidence/2026-12-29-usability/audit.log)
  - baseline: `docs/` and `examples/` absent, no `tools/ofx.py`, and the
  current `probe-env.py` output.
- [`../evidence/2026-12-29-usability/quickstart.log`](../evidence/2026-12-29-usability/quickstart.log)
  - the quick-start commands on a clean clone.

## 2. First-time journey: the twelve questions

| # | Question | Answer before this pass | Evidence | Verdict |
| --- | --- | --- | --- | --- |
| 1 | Understand the purpose in 30 seconds? | The README opens with "engineering reference and starting template"; the purpose is accurate but the first screen is dense and does not say what to do first | `README.md` opening | Partial |
| 2 | Is the intended audience clear? | Yes: engineers and AI agents writing, porting, reviewing or debugging GPU OFX plug-ins | `README.md` "Who it is for" | Yes |
| 3 | Can and cannot do? | Mostly, but the line between implemented, tested, experimental and planned was scattered | `README.md` "What it is not", `references/verification-status.md` | Partial |
| 4 | Supported operating systems and hosts? | The requirements table lists Linux and Windows; hosts are named; verified hosts are in the matrix | `README.md` table, `references/verification-matrix.tsv` | Yes |
| 5 | Prerequisites in one place? | Split between the README table, `tools/probe-env.py` and template build scripts | `README.md`, `tools/probe-env.py` | Partial |
| 6 | Which installation path applies? | No single "start here" decision; a reader must compare templates in the README and the workflow doc | `README.md` template table | Partial |
| 7 | Can installation be verified? | The probe exists and reports capabilities, but it gave no next action when a capability was missing | `probe-env.py` output in `audit.log` | Partial |
| 8 | One recommended first example? | Not named as "the first one"; several templates are offered side by side | `README.md`, `SKILL.md` routing table | No |
| 9 | Create and build a basic plug-in from one short guide? | Possible across the README, `build-workflow.md` and template headers, but no single quick start existed | `docs/` absent in `audit.log` | No |
| 10 | Run tests without understanding the architecture? | Yes, once the reader finds `./run-tests.sh` or a template's `test/` runner; the README buried it in "Usage" | `run-tests.sh`, `README.md` | Partial |
| 11 | Are errors actionable? | Build scripts name their failures; the probe printed facts but not always the fix; there was no troubleshooting index | `probe-env.py`, template build scripts | Partial |
| 12 | Is the next step obvious? | The routing table in `SKILL.md` serves agents well; a person had no single "next" page | `SKILL.md`, `README.md` | Partial |

## 3. Verified friction points

Each item states the user, the journey point, current behaviour, why it costs
time, the proposed improvement, the files involved, priority, acceptance
criteria and the evidence.

### U1 - No quick start for the first successful result (P0)

- **User:** a developer new to the repository.
- **Journey point:** after deciding to try it, before the first build.
- **Current behaviour:** no `docs/quickstart.md` existed; the path required
  reading the README "Usage" section plus template build headers.
- **Why it costs time:** the first build asks for choices (template, generator,
  OS shell) before showing one result that works.
- **Proposed improvement:** `docs/quickstart.md` with prerequisites, clean-clone
  commands for the CPU filter, expected output, what each stage proves, install
  in a host, failures and next reading.
- **Files:** `docs/quickstart.md`, link from `README.md`.
- **Acceptance criteria:** a reader reaches a passing contract test from a
  clean clone with four commands; the guide names what it proves and does not.
- **Evidence:** `audit.log` shows `docs/` absent; `quickstart.log` records the
  clean-clone run.

### U2 - Positioning hides the entry point (P0)

- **User:** a developer who found the repository from search or word of mouth.
- **Journey point:** the first screen of `README.md`.
- **Current behaviour:** the README starts with background and long path and
  template inventories; there is no one-sentence value line, no maturity
  overview and no "start here" block.
- **Why it costs time:** a new reader must parse internal architecture before
  learning whether this fits their task.
- **Proposed improvement:** add an orientation block at the top (what it is,
  who it is for, quick start, capability and maturity table, workflow diagram),
  keep the detailed inventories below and link the roadmaps.
- **Files:** `README.md`.
- **Acceptance criteria:** the first screen states what, who, first command and
  how to verify; implemented, tested, experimental and planned are separate.
- **Evidence:** `README.md` before this pass (no top quick-start block).

### U3 - No troubleshooting index (P0)

- **User:** a developer whose build or host load failed.
- **Journey point:** any failure from setup to host load.
- **Current behaviour:** failures were documented inside the owning technical
  references; there was no one page that maps a symptom to a cause, a command
  and the owner document.
- **Why it costs time:** the reader must know which reference file owns the
  error before searching it.
- **Proposed improvement:** `docs/troubleshooting.md` with a short summary,
  likely cause, diagnostic, next action, exact command and owning document for
  each common failure.
- **Files:** `docs/troubleshooting.md`, links from `README.md` and quickstart.
- **Acceptance criteria:** each common failure has all six fields and keeps the
  full log available.
- **Evidence:** the failure strings in the template build scripts and
  `probe-env.py` had no common index; `audit.log` has the baseline.

### U4 - The probe reports facts but not next actions (P0)

- **User:** a developer choosing a template or checking prerequisites.
- **Journey point:** install verification and template choice.
- **Current behaviour:** `tools/probe-env.py` prints tools, capabilities,
  suites and fitting templates, then stops; a missing capability (`[--]`) has
  no fix line next to it.
- **Why it costs time:** the reader must open references to learn that
  `build.onnx` needs `ONNXRUNTIME_ROOT`, or that a missing compiler and CMake
  are installed separately.
- **Proposed improvement:** add a "next steps" block derived from the missing
  capabilities and the fitting templates, and keep `--json` as the machine
  contract.
- **Files:** `tools/probe-env.py`, `docs/troubleshooting.md`, docs references.
- **Acceptance criteria:** the self-test covers the next-step lines; a machine
  with a missing prerequisite prints the action that fixes it.
- **Evidence:** `audit.log` shows the probe output without next-step guidance.

### U5 - No example collection named per layer (P1)

- **User:** a developer learning by running a working plug-in.
- **Journey point:** after the first build, choosing a second example.
- **Current behaviour:** six templates exist and are described in the README;
  there is no per-example page with build command, expected output, limits and
  verification status in one row.
- **Why it costs time:** the reader must join three documents to learn what an
  example proves and what it does not.
- **Proposed improvement:** `docs/examples.md` and `python tools/ofx.py examples`.
- **Files:** `docs/examples.md`, `tools/ofx.py`, `README.md`.
- **Acceptance criteria:** every template has one example row and command;
  verification status is stated and cites the matrix/evidence.
- **Evidence:** `audit.log` shows `examples/` absent; templates covered by
  `README.md`.

### U6 - No single consistent entry command (P1)

- **User:** a developer running common tasks from any shell.
- **Journey point:** doctor, create, build, test, validate.
- **Current behaviour:** each task has its own script and naming
  (`probe-env.py`, `new-template.py`, `build.sh`/`build.bat`,
  `test/run-tests.*`, `check-install.py`), with no shared help or defaults.
- **Why it costs time:** the reader must remember several entry points and
  platform spellings, and CI help differs from local help.
- **Proposed improvement:** a thin `tools/ofx.py` wrapper that calls existing
  tools (no duplicate toolchain) with `doctor`, `examples`, `init`, `build`,
  `test`, `validate`.
- **Files:** `tools/ofx.py`, `README.md`, `docs/quickstart.md`,
  `references/test-runs-and-tools.md`.
- **Acceptance criteria:** each verb has `--help`, meaningful exit codes, and
  delegates to the existing script; `--json` is available where the underlying
  tool has it; a self-test runs without a compiler.
- **Evidence:** `audit.log` shows `tools/ofx.py` absent.

### U7 - Capability maturity is not visible at a glance (P0/P1)

- **User:** a developer deciding whether a feature is usable or planned.
- **Journey point:** evaluating the repository before investing time.
- **Current behaviour:** verified, experimental and planned work lived in
  `references/verification-status.md`, `references/improvement-backlog.md` and
  the factory docs; the README had no single table.
- **Why it costs time:** a planned capability could be mistaken for an existing
  one, or an existing one missed.
- **Proposed improvement:** a maturity table in `README.md` using the existing
  labels, with links to the verification matrix and roadmap.
- **Files:** `README.md`, `references/strategic-roadmap.md`.
- **Acceptance criteria:** every capability row says implemented/tested,
  implemented-not-tested-everywhere, experimental or planned, with a link to
  its owner and no claim beyond the labels.
- **Evidence:** audit of `README.md` found no maturity table.

### U8 - The autonomous pipeline and factory evolution are not written down (P1/P2)

- **User:** a contributor or agent planning the next phase.
- **Journey point:** moving from manual workflows to specification, host
  execution, validation and repair.
- **Current behaviour:** the factory has stages, gates and a runner, and
  Resolve automation exists for specific prototypes, but there is no single
  architecture document that connects specification, architecture selection,
  generation, host execution, validation, diagnosis and repair, no factory
  evolution plan and no validation-strategy boundary table.
- **Why it costs time:** each new feature is planned from scratch and risks
  duplicating the factory or weakening the evidence rules.
- **Proposed improvement:** four reference documents: strategic roadmap,
  autonomous plugin engineering architecture, factory evolution, and autonomous
  validation strategy.
- **Files:** `references/strategic-roadmap.md`,
  `references/autonomous-plugin-engineering.md`,
  `references/factory-evolution.md`, `references/autonomous-validation.md`.
- **Acceptance criteria:** each document states components, interfaces,
  boundaries and what remains unverified; backlog rows carry measurable
  acceptance criteria and dependencies.
- **Evidence:** tree inspection of `references/` before this pass (no such
  documents).

## 4. Existing functionality to reuse

The audit found substantial reusable capability; the plan extends it instead
of replacing it:

- `tools/probe-env.py` - machine capabilities, evidence per fact, `--json`,
  `--need` and self-test; now also next-step guidance.
- `tools/new-template.py` - identity substitution into committed template
  bytes, refusal on leftover parent identity, `--check-spec`, `--check-fork`,
  `--verify`.
- `tools/factory.py` and `tools/factory-specs/` - ten gates, reports, answer
  store, refusals and timeouts.
- `tools/ofx-install.py`, `tools/check-install.py`, `tools/check-bundles.py`,
  `tools/bundle-manifest.py` - install, load and bundle checks.
- `tests/resolve/` and `tests/openfx-runner/` - host execution prototypes and
  a third-party host harness.
- `testkit/` and template test runners - contract, artifact, parity and golden
  checks.
- `references/` - the subject-owned engineering knowledge and its ledger.

## 5. Priorities and acceptance criteria

| Priority | Item | Acceptance |
| --- | --- | --- |
| P0 | U1 quick start | clean-clone CPU build and test pass with the documented commands; evidence logged |
| P0 | U2 README positioning | first screen names value, audience, quick start and maturity |
| P0 | U3 troubleshooting | each common failure has cause, diagnostic, action, command, link |
| P0 | U4 probe next steps | missing capability prints the action; self-test covers it |
| P0 | U7 maturity table | implemented/tested/experimental/planned separated with links |
| P1 | U5 examples | one row per template with commands, output, limits, status |
| P1 | U6 `ofx` entry point | thin wrapper over existing tools; help, exit codes, self-test |
| P1 | U8 architecture docs | roadmap, architecture, factory evolution and validation docs pass the docs gate |
| P2 | Host execution and repair | backlog rows with acceptance criteria; not claimed as implemented |

## 6. Verified versus assumed

Verified in this pass: the state of the tree (`audit.log`), the commands on a
clean Windows clone (`quickstart.log`), the probe's output and the docs gate.
Assumed, not yet tested: a Linux/macOS reader following the guide, a fresh
machine with no toolchain, and a first-time user installing into a commercial
host. Each is a candidate acceptance run in
[`improvement-backlog.md`](improvement-backlog.md); none is claimed as done.

## 7. What this audit does not change

It does not reorder or weaken the engineering safeguards: the provenance
labels, the docs gate, the host evidence matrix, the no-claim-beyond-what-ran
rule and the split-never-delete rule stay in force. Usability work adds a path
to the existing evidence; it does not replace the evidence.
