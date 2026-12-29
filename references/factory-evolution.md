# Factory evolution plan

The factory in `tools/factory.py` already runs a JSON specification through ten
gates, writes `report.json` and `report.html`, uses a held-out answer store
under `.validation/answer-store` and refuses incomplete specifications. This
plan extends it for the autonomous pipeline without breaking the existing
specification files, templates, tools or verification mechanisms. It is a plan:
only the compatibility rules and current shape are verified here.

**Labels:** **[V]** verified in this repository; **[I]** inferred from the tree;
**[B]** external evidence; **[U]** not verified.

## 1. What must not break

- **Existing specifications** in `tools/factory-specs/` stay valid. New fields
  are optional or have documented defaults.
- **Gate order and refusal reasons** stay stable: G1 stops on a blank
  requirement or open question; G2 refuses a check that contradicts the
  specification; G8 stops with `host: NOT RUN`; a failing stage is retried at
  most three times.
- **Answer-store rule:** only the project's git-ignored
  `.validation/answer-store` directory is accepted; every other path is refused
  and the error names that directory.
- **Report artifacts:** `report.json` and `report.html` remain written from the
  artifacts; new sections are additive.
- **Command line:** existing flags (`--spec`, `--out`, `--answer-store`,
  `--transcript`, `--selftest`) keep their behaviour and exit codes.
- **Templates and tests:** the factory emits or verifies against templates; a
  factory improvement must not change a template's contract or weaken its
  ladder.

## 2. Extension points

| Extension | Shape | Compatibility rule |
| --- | --- | --- |
| Open questions list | optional `questions` array in the spec | old specs have none; a blocking question behaves like G1 refusal |
| Architecture record | optional `decision.record` path or inline reason list | existing `decision.architecture` and `decision.rejected` stay accepted |
| Host adapter call | optional `host.adapter` and `host.render` block | absent means the current `host: NOT RUN` path; an adapter never fakes a render |
| Validation report | additive `validation` object in `report.json` | missing means "not run", never "pass" |
| Diagnosis record | additive `diagnosis` object on a failed run | only produced when a failure exists |
| Repair record | additive `repairs` list with attempt numbers and patch hashes | bounded by the existing retry limit and a separate repair limit |
| Machine-readable tool output | `--json` on new verbs where useful | human text stays a summary; the JSON is the contract |

## 3. Evolution stages

### Stage 1 - thin entry points (started)

Add `tools/ofx.py` as a wrapper over existing tools; do not move logic out of
them. Add next-step guidance to `tools/probe-env.py` behind its existing
human output; `--json` stays stable. Acceptance: all existing self-tests and
template gates stay green.

### Stage 2 - specification builder and open questions

Add a builder that converts a description into the existing JSON shape and
lists gaps as questions. It must reuse the factory's validation and G1 refusal,
not reimplement them. Acceptance: a brief description produces either a valid
existing-shape spec or a list of blocking questions; no invented values for
missing critical fields; factory self-test extended.

### Stage 3 - architecture decision record

Fill the existing `decision` block from capability facts and the template
catalogue; write a Markdown record beside the spec. Acceptance: every rejected
architecture carries a one-sentence reason; the chosen template exists; the
docs gate and factory self-test pass.

### Stage 4 - validation report and host adapter boundary

Extend the report with per-check rows (`pass`, `fail`, `skip`, `not-run`) and
evidence paths. Add a host adapter interface without changing the default
`host: NOT RUN` behaviour. Acceptance: a run without a host shows `not-run`
rows and no false pass; the existing G8 refusal text is unchanged for specs
without a host block.

### Stage 5 - diagnosis and bounded repair

Add failure classification and a repair loop with explicit limits, patch log
and stop rules. Acceptance: on a seeded fault the loop classifies it, proposes
a narrow patch, records it and stops after the limit; it never edits acceptance
criteria and never leaves a failing test green by skipping it.

### Stage 6 - advanced generation and performance

Add templates for new categories first (with their own ladders), then generator
targets. Extend performance reporting from the existing benchmark tools. Each
category or report is admitted only with an evidence log.

## 4. Compatibility checks for every change

- `python tools/factory.py --selftest` stays green; its count only grows.
- `python tools/check-docs.py` stays green; new documentation has a ledger row
  when it lives under `references/`.
- `python tools/new-template.py --selftest`, `--check-spec` and `--check-fork`
  stay green.
- `python tools/probe-env.py --self-test` and `python tools/ofx.py --selftest`
  stay green.
- Existing specs in `tools/factory-specs/` run unchanged.
- Answer-store refusal for outside paths stays covered.
- Evidence rows and `verification-status.md` change only when a run happened.

## 5. Risks and stop conditions

- **Two sources of truth.** Any rule repeated from `ai-plugin-factory.md` or
  another owner must be a link; if a new document needs a rule, move it to the
  owner once.
- **False progress on skipped layers.** A report that counts `not-run` as pass
  is a defect; the self-test must show the refusal.
- **Repair loops that hide defects.** A patch that relaxes a threshold or deletes
  a test is forbidden; the sandbox check and factory gate must fail it.
- **Template drift.** New categories get templates with tests before the factory
  accepts them; the factory never generates an unsupported context silently.
- **Host assumptions.** The factory stops at G8 unless a real adapter produced
  host evidence; it must not infer a host result from a build.
