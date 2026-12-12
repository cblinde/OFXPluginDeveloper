# The Resolve prototypes, and none of them has been run

## 1. Appendix: the full prototypes (none of them has been run)


Kept as implementation references, in the shape the task specified. The `# unverified`
comments mark calls that were read out of the scripting documentation and never
executed; a comment without that marker is ordinary Python. Nothing in this
appendix is code in the tree: no file imports it, no test runs it, and
`tools/check-docs.py` does not parse it.

### 1.1 A - process management (`runner/resolve_process.py`)

```python
# NOT RUN. Nothing here touches DaVinciResolveScript; what is unverified is
# whether -nogui is enough to reach a usable API, and that is 13.2's question.
import subprocess
from pathlib import Path


class ResolveProcess:

    def __init__(self, executable, use_nogui=True):
        self.executable = Path(executable)
        self.use_nogui = use_nogui
        self.process = None
        self.pid = None

    def start(self):
        if not self.executable.exists():
            raise FileNotFoundError(self.executable)

        arguments = [str(self.executable)]
        if self.use_nogui:
            arguments.append("-nogui")   # unverified: documented as "API keeps working"

        self.process = subprocess.Popen(arguments, cwd=str(self.executable.parent))
        # The PID we started is the only process this class may ever stop. Never
        # taskkill /IM: that kills a Resolve the user already had open.
        self.pid = self.process.pid
        return self.pid

    def is_running(self):
        return self.process is not None and self.process.poll() is None

    def died_early(self):
        # A process that exits during startup has already told you everything.
        return self.process is not None and self.process.poll() is not None

    def stop(self, grace=30):
        if not self.is_running():
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
```

Startup is **not** proven by `start()`: readiness is `connect_to_resolve()` in
13.2 returning a project-backed object, and that call owns the startup timeout.
A started process that never initialises is the failure this split exists to make
visible; a timeout kept here as well would only be a second number to keep in
step.

**A timeout has to say why.** The host writes the answer to its own log - still
loading, a window waiting for a click, an OFX scan that failed - and none of it
reaches the scripting API, so `connect()` takes the log path and appends its last
lines to the `TimeoutError` (`host_log_tail()` in `resolve_api.py`, called by
`poc.py` with `host_log_path()`). Two sessions on 2026-11-27 sat at `connect()`
for ten minutes with a host that was up; the log would have named the reason in
one line.

### 1.2 B - connection (`runner/resolve_api.py`)

```python
# NOT RUN.
import os
import sys
import time


def scripting_api_dir():
    # Windows: %PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting
    # Discovery, not a literal: the application directory is not fixed either.
    return os.environ.get("RESOLVE_SCRIPT_API")


def connect_to_resolve(timeout=120, poll=2.0):
    api_dir = scripting_api_dir()
    if not api_dir:
        raise RuntimeError("RESOLVE_SCRIPT_API is not set")

    modules = os.path.join(api_dir, "Modules")
    if modules not in sys.path:
        sys.path.insert(0, modules)

    import DaVinciResolveScript as dvr  # unverified: the module name is the documented one

    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            resolve = dvr.scriptapp("Resolve")   # unverified: None until Resolve runs
        except Exception as error:               # the bridge raises while starting up
            last_error = error
            resolve = None

        if resolve:
            manager = resolve.GetProjectManager()          # unverified
            if manager and manager.GetCurrentProject():    # unverified: project open?
                return resolve

        time.sleep(poll)

    raise TimeoutError(f"no Resolve after {timeout}s (last error: {last_error})")
```

`scriptapp("Resolve")` returning an object is not enough: the documented
behaviour is that it answers `None` until Resolve runs with a project open, so
the readiness condition includes `GetCurrentProject()`.

### 1.3 C - project and render management (`runner/render_manager.py`)

```python
# NOT RUN.
import time
from pathlib import Path


def load_project(resolve, project_path):
    manager = resolve.GetProjectManager()        # unverified
    project = manager.LoadProject(str(project_path))   # unverified
    if not project:
        raise RuntimeError(f"could not load project: {project_path}")
    return project


def render_project(project, output_directory, custom_name="test", timeout=600):
    out = Path(output_directory)
    out.mkdir(parents=True, exist_ok=True)

    settings = {
        "TargetDir": str(out),          # unverified: key names per the shipped API doc
        "CustomName": custom_name,
        "SelectAllFrames": True,
    }
    # A range test sets MarkIn/MarkOut *instead of* SelectAllFrames; setting both
    # is how a test silently renders frame 0 and calls it a pass.
    if not project.SetRenderSettings(settings):        # unverified
        raise RuntimeError("SetRenderSettings refused the map")

    # What is already in the directory decides what this run produced: a stale
    # file from the previous run would otherwise satisfy every check below.
    before = {path.name for path in out.glob(f"{custom_name}*")}

    job_id = project.AddRenderJob()                    # unverified: "" on failure
    if not job_id:
        raise RuntimeError("AddRenderJob returned no job id")

    if not project.StartRendering([job_id], isInteractiveMode=False):   # unverified
        raise RuntimeError("StartRendering refused the job")

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not project.IsRenderingInProgress():        # unverified
            break
        time.sleep(2)
    else:
        project.StopRendering()                        # unverified
        raise TimeoutError(f"render {job_id} exceeded {timeout}s")

    status = project.GetRenderJobStatus(job_id)        # unverified: dict OR error string
    if not isinstance(status, dict):
        raise RuntimeError(f"GetRenderJobStatus returned a string: {status}")

    job_status = status.get("JobStatus")
    if job_status != "Complete":
        raise RuntimeError(f"render failed: {job_status} ({status.get('Error')})")

    # "Complete" is a claim about the job, not about the file: a file that is
    # still being flushed looks exactly like one that finished.
    produced = sorted(path for path in out.glob(f"{custom_name}*") if path.name not in before)
    if not produced:
        raise RuntimeError(f"job Complete but it wrote nothing new in {out}")
    newest = max(produced, key=lambda path: path.stat().st_mtime)
    if newest.stat().st_size == 0:
        raise RuntimeError(f"job Complete but {newest.name} is empty")

    return {"job": job_id, "status": status, "file": str(newest)}
```

### 1.4 D - prepared projects (`projects/`)

No code. One `.drp` per case, saved by hand on a known Resolve version, with the
plug-in applied, the parameters set and the render range defined. The harness
loads them and never edits them: the `.drp` container is undocumented and its
schema moves between versions.

This table is a plan, not a measurement: the "applied" and "parameters set" halves
are exactly what no export from this host has carried (§5 measured an empty
`<EffectFiltersBA/>`), and the delivery route that makes such a file workable is
outside the project: a model path from the environment or from a sidecar beside
the bundle rather than from the parameter, and the `.drp` only has to carry the
effect (§5, `packaging-standards.md` §1).

| Project | Test | Purpose |
|---|---|---|
| `basic_ofx_test.drp` | basic render | the plug-in runs at all |
| `rgba_test.drp` | alpha | RGBA and alpha survive the host |
| `gpu_test.drp` | CUDA | the declared GPU path renders |
| `parameter_low.drp` / `parameter_high.drp` | parameter bounds | the edges of the parameter range |
| `resolution_test.drp` | 4K | the largest window a host without tiling hands you |

### 1.5 E - image integrity (`validation/image_integrity.py`)

```python
# NOT RUN. Needs OpenImageIO + numpy, which this repository does not have yet.
import numpy as np
import OpenImageIO as oiio


def validate_image(path, expect=None, allow_black=False):
    expect = expect or {}

    image = oiio.ImageInput.open(str(path))
    if image is None:
        raise RuntimeError(f"could not open image: {path}")

    spec = image.spec()
    pixels = image.read_image(format=oiio.FLOAT)
    image.close()

    if pixels is None:
        raise RuntimeError("empty image")
    pixels = np.asarray(pixels)
    if pixels.size == 0:
        raise RuntimeError("empty image")

    problems = []
    if "width" in expect and spec.width != expect["width"]:
        problems.append(f"width {spec.width} != {expect['width']}")
    if "height" in expect and spec.height != expect["height"]:
        problems.append(f"height {spec.height} != {expect['height']}")
    if "channels" in expect and spec.nchannels != expect["channels"]:
        problems.append(f"channels {spec.nchannels} != {expect['channels']}")

    if not np.isfinite(pixels).all():
        problems.append("NaN or Inf")

    # A constant frame is a policy, not a verdict: an identity test is meant to
    # be constant, and a black frame can be the correct answer.
    if not allow_black and float(np.max(np.abs(pixels))) == 0.0:
        problems.append("completely black")

    if problems:
        raise RuntimeError("; ".join(problems))

    return {
        "width": spec.width,
        "height": spec.height,
        "channels": spec.nchannels,
        "format": str(spec.format),
        "pixel_count": int(pixels.size),
        "status": "PASS",
    }
```

Alpha is checked by the channel count and by comparing the alpha plane in 13.6,
not by a separate rule here.

### 1.6 F - image comparison (`validation/image_comparison.py`)

```python
# NOT RUN. Same dependency as 13.5.
import numpy as np


def compare_images(reference, rendered, tolerance):
    reference = np.asarray(reference, dtype=np.float64)
    rendered = np.asarray(rendered, dtype=np.float64)

    if reference.shape != rendered.shape:
        return {"status": "FAIL", "reason":
                f"shape {rendered.shape} != reference {reference.shape}"}

    difference = np.abs(reference - rendered)
    # A single-channel image arrives as HxW; give it the channel axis so the
    # per-channel loop below does not index a row.
    if difference.ndim == 2:
        difference = difference[..., None]

    for key in ("max_mae", "max_pixel_error"):
        if key not in tolerance:
            raise KeyError(f"tolerance is missing {key}")

    mae = float(np.mean(difference))
    worst = float(np.max(difference))
    rmse = float(np.sqrt(np.mean(difference ** 2)))
    peak = 1.0
    psnr = float("inf") if rmse == 0 else 20.0 * np.log10(peak / rmse)

    # Per-channel, because alpha is not graded like colour and a single global
    # number hides a broken plane.
    per_channel = [float(np.max(difference[..., c])) for c in range(difference.shape[-1])]
    limits = tolerance.get("per_channel_max") or [tolerance["max_pixel_error"]] * len(per_channel)

    failures = []
    if mae > tolerance["max_mae"]:
        failures.append(f"mae {mae:.3e} > {tolerance['max_mae']:.3e}")
    if worst > tolerance["max_pixel_error"]:
        failures.append(f"max {worst:.3e} > {tolerance['max_pixel_error']:.3e}")
    for channel, (value, limit) in enumerate(zip(per_channel, limits)):
        if value > limit:
            failures.append(f"channel {channel} max {value:.3e} > {limit:.3e}")

    return {
        "status": "FAIL" if failures else "PASS",
        "mae": mae,
        "max_pixel_error": worst,
        "rmse": rmse,
        "psnr": psnr,
        "per_channel_max": per_channel,
        "failures": failures,
    }
```

Tolerances come from the reference, as they do in `testkit/contract_main.cpp`
(`name.<fuzz>.fuzz`), never from one global number: a CPU reference keeps its
exact demand and only the reference a device cannot reproduce bit for bit gets a
bound. Compare only after both images are in the same representation - same
depth, same transfer characteristic, same channel order.

### 1.7 G - CPU/GPU comparison (`validation/cpu_gpu_comparison.py`)

```python
# NOT RUN.
from pathlib import Path

from validation.image_comparison import compare_images


def run_cpu_gpu_comparison(render, load, backend_of, cpu_project, gpu_project,
                           output_dir, cpu_backend, gpu_backend, tolerance):
    # The backend is declared by the plug-in, not inferred from which project
    # rendered: Resolve's GPU mode is a user preference, so two projects do not
    # prove two backends. `render` writes the file; `backend_of` reads the
    # declaration the plug-in left beside it (a log line, a sidecar, a param).
    cpu = render(cpu_project, Path(output_dir) / "cpu")
    gpu = render(gpu_project, Path(output_dir) / "gpu")

    cpu_declared = backend_of(cpu["file"])
    gpu_declared = backend_of(gpu["file"])
    if cpu_declared != cpu_backend:
        raise RuntimeError(f"CPU run declared {cpu_declared!r}, wanted {cpu_backend!r}")
    if gpu_declared != gpu_backend:
        raise RuntimeError(f"GPU run declared {gpu_declared!r}, wanted {gpu_backend!r}")

    result = compare_images(load(cpu["file"]), load(gpu["file"]), tolerance)
    result["cpu"] = cpu
    result["gpu"] = gpu
    return result
```

### 1.8 H - PowerShell entry point (a sketch, not committed)

Nothing in this tree implements this file: it is here as the entry point a
Windows seat would start from, and the `# NOT RUN.` on its first line says so.

```powershell
# NOT RUN.
param(
    [Parameter(Mandatory = $true)][string]$PluginPath,
    [string]$Configuration = "Release",
    [switch]$EnableCUDA,
    [int]$TimeoutSeconds = 600
)

$ErrorActionPreference = "Stop"

# The dependencies the task asks for, checked before anything starts: a missing
# interpreter or an unset API path otherwise surfaces as "could not connect".
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "python is not on PATH; install it or call the orchestrator directly"
}
if (-not $env:RESOLVE_SCRIPT_API) {
    throw "RESOLVE_SCRIPT_API is not set; point it at the Resolve scripting folder"
}

$RepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if (-not (Test-Path $PluginPath)) { throw "plugin not found: $PluginPath" }
$Plugin = (Resolve-Path $PluginPath).Path
if (-not (Test-Path (Join-Path $RepoRoot "tests\resolve"))) {
    throw "tests\resolve is missing; run from a full checkout"
}

$env:PYTHONPATH = "$env:PYTHONPATH;$env:RESOLVE_SCRIPT_API\Modules"

$arguments = @(
    "-m", "tests.resolve.runner.test_orchestrator",
    "--plugin", $Plugin,
    "--configuration", $Configuration,
    "--timeout", $TimeoutSeconds,
    "--repo-root", $RepoRoot
)
if ($EnableCUDA) { $arguments += "--cuda" }

& python @arguments
$exit = $LASTEXITCODE

# Reports survive a failure; the process does not survive the run.
if ($exit -ne 0) {
    Write-Host "Resolve test suite failed with exit $exit; reports kept in tests/resolve/reports"
    exit $exit
}
Write-Host "Resolve test suite completed"
exit 0
```

The orchestrator it calls owns the cleanup, because the PowerShell wrapper cannot
know whether Resolve was started. A `finally` there quits through the API and
falls back to terminating the recorded PID.

### 1.9 I - orchestrator (`runner/test_orchestrator.py`)

```python
# NOT RUN. Pseudocode from the task, made concrete; every call into Resolve is
# unverified. Imports omitted: time, ResolveProcess, connect_to_resolve,
# load_project, render_project, validate_image, compare_images, load,
# load_test_cases, validate_plugin, install_plugin, write_reports, sys.
def run_test_suite(config):
    results = []
    resolve = None
    process = None

    try:
        validate_plugin(config.plugin_path)
        install_plugin(config.plugin_path, config.host_dir)
        process = ResolveProcess(config.executable, use_nogui=True)
        process.start()
        resolve = connect_to_resolve(timeout=config.startup_timeout)

        for case in load_test_cases(config.cases_dir):
            started = time.monotonic()
            try:
                project = load_project(resolve, case.project)
                rendered = render_project(project, case.output_dir,
                                          custom_name=case.name,
                                          timeout=config.timeout)
                integrity = validate_image(rendered["file"], case.expect)
                if case.reference:
                    verdict = compare_images(load(rendered["file"]),
                                             load(case.reference), case.tolerance)
                    if verdict["status"] != "PASS":
                        raise RuntimeError(f"reference mismatch: {verdict['failures']}")
                results.append({"name": case.name, "status": "PASS",
                                "seconds": time.monotonic() - started,
                                "integrity": integrity,
                                "artifacts": [rendered["file"]]})
            except Exception as error:
                results.append({"name": case.name, "status": "FAIL",
                                "seconds": time.monotonic() - started,
                                "error": str(error)})
    finally:
        if resolve is not None:
            try:
                resolve.Quit()          # unverified: the documented clean exit
            except Exception:
                pass
        if process is not None:
            process.stop()              # only the PID this run started
        # Reports are written here rather than after the loop so a crash still
        # leaves them; a reporting bug must not replace the failure it describes.
        try:
            write_reports(results, config.report_dir)   # JSON, HTML, JUnit XML
        except Exception as error:
            print(f"could not write reports: {error}", file=sys.stderr)

    return results
```
