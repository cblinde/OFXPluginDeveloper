# AGENTS.md

A plan library plus nine buildable OpenFX plug-ins. This file routes; the
reasoning lives in the documents it points at. Keep it a router.

## Commands

```bash
./run-tests.sh                              # docs check + every build + every suite
templates/minimal-ofx/build.sh              # one plug-in, from a clean checkout
python3 tools/check-docs.py                 # documentation drift, ~4 s
python3 tools/ofx.py doctor                 # probe-env + next steps (doctor, examples, init, build, test, validate)
```

The rest - `check-runtime.py`, `bench_ep.py`, `model_probe.py`, `fetch-ort.ps1`,
`make-testmodels.py`, `measure-halo.sh`, `sweep-vram.sh`, and `ofx.py` - each with
its arguments, and the `ONNXRUNTIME_ROOT`, `CPU_ONLY` and `.venv/` rules: `references/test-runs-and-tools.md` §1, "The tools on their own".

## Read order

| Task | Read, in this order | Skip |
|---|---|---|
| First plug-in, or a person new to this repo | `docs/quickstart.md` -> `docs/troubleshooting.md` -> `docs/examples.md`; `python3 tools/ofx.py doctor`, then `init`/`build`/`test`/`validate` | the design docs until a step fails |
| New plug-in | `python3 tools/probe-env.py` -> `SKILL.md` §1 and §3 -> `references/cmake-and-linking.md` -> copy `templates/minimal-cuda-ofx/` (CPU only: `templates/minimal-ofx/`; no source clip: `templates/minimal-generator-ofx/` and `references/generators.md`; pixel shift or coordinate map: `templates/minimal-transform-ofx/` and `references/build-workflow.md`; constant-colour blend: `templates/minimal-composite-ofx/` and `references/build-workflow.md`; pointwise overlay: `templates/minimal-overlay-ofx/` and `references/build-workflow.md`; OpenCL, host queue or its own device: `templates/minimal-opencl-ofx/` and `references/opencl-backend.md`; Vulkan it owns: `templates/minimal-vulkan-ofx/` and `references/vulkan-compute.md`) | host quirks until a host misbehaves |
| Debug a symptom | `references/debugging-and-symptoms.md` -> `references/pattern-index.md` -> `references/cuda-streams-and-memory.md` or `references/pixel-formats-and-pitch.md` | the design docs, until the symptom names a file |
| A slow render, progress bar, Cancel or host abort | `references/progress-and-abort.md` -> `references/ofx-lifecycle-and-threads.md` | the model and packaging docs |
| AI-model decision | `references/ai-architectures-and-runtimes.md` -> `references/onnx-and-tensorrt.md` -> `templates/onnx-inference-ofx/` | CUDA kernel detail |
| Check a `[B]` claim | `references/verification-status.md` -> its `evidence/` link | the design docs, until the evidence contradicts them |
| Host behaviour differs | `references/host-resolve.md` -> `references/host-nuke-scratch-natron.md`, grades A/B/C | anything claiming a host was tested |
| Test in Resolve | `references/resolve-automation.md` §14, §15, §17 -> `tests/resolve/README.md` | the host quirks until a run fails |
| Plan an improvement, or the agent platform | `references/improvement-backlog.md` -> the document that owns the subject; for the platform, `references/strategic-roadmap.md` -> `references/autonomous-plugin-engineering.md`, `references/factory-evolution.md`, `references/autonomous-validation.md`, `references/competitive-analysis.md` and `references/ai-plugin-factory.md` | nothing: a row is a candidate, not a claim |
## Hard rules

1. **Never claim a host render is verified beyond what ran.** Resolve Studio 21.2
   ran `tests/resolve/poc.py` for the reference template (CPU gain and the doubled
   gain), killed the host with a job in flight, loaded the OpenCL template (which
   arrives with `opencl=0`), supplied a CUDA stream on all eight CUDA-template renders, and loaded the inference template on its CPU path and,
   from a four-file provider-only bundle, on the CUDA path with `all nodes on CUDA`;
   a CUDA-13 provider loaded there too, because that machine has the toolkit on
   `PATH`. `testkit/verify-bundle.bat` took the reference bundle through tier 3 on
   Auto and on CUDA, and `NatronRenderer` rendered one 256×256 frame. No tiled
   host, no second GPU, no third host. `references/verification-matrix.tsv` is the
   per-run record, and the authority for every host claim in prose.
2. **Claim nothing a compiler, `nm` or a test did not prove.** `[V]` means the
   command ran in this repository; `[I]` means inferred; `[B]` means external
   evidence. Labels are defined in `references/cmake-and-linking.md`.
3. **Measure before wording a performance claim.** The gain kernel's throughput,
   the CPU loop it replaces and the cost of a frame copy are measured on one
   RTX 3060 (`evidence/2026-11-24-windows/`), and the ONNX Runtime CUDA provider is
   measured on the same card (`references/onnx-and-tensorrt.md` §5). Nothing is
   measured on a second GPU, inside a host, or on a vendor other than NVIDIA.
4. **Keep the docs passing `python3 tools/check-docs.py`.** It runs in
   `./run-tests.sh` and in CI, and checks links, anchors, count drift, duplicated
   measurements and provenance labels. A document is split, never shortened by
   deletion: one owner per fact, a copy elsewhere is a link (`SKILL.md` rule 15).
5. **Never commit build output** (`build/`, `*.ofx`, `*.ptx`, `.ofx-ref/`).
6. **No arbitrary sleeps; wait on a condition.** Poll with backoff and exit when the target is ready or gone (`resolve_api.poll_delay`, `connect(process=...)`); batch reads and checks.
7. **Never store anything outside the project directory.** Write all files, logs, caches and temporary data under the project root only.

**Labels:** **[V]** verified here, **[I]** inferred, **[B]** external evidence; definitions in `references/cmake-and-linking.md`. What actually runs, with counts: `references/test-runs-and-tools.md` §1. What a build proves, and what it cannot: `references/debugging-and-symptoms.md` §5.
