# Progress, Cancel and host abort for slow renders

What a render that can hold a frame for a second or more must report, how a user
stop differs from a failure, and how to test both without a GUI host.

**Provenance.** **[V]** verified in this repository (compiled, run or measured);
**[I]** inferred from an OpenFX header or documented behaviour, not demonstrated
here; **[B]** external evidence, grade B in `host-resolve.md`. Unmarked
statements are design guidance that follows from the contract, not measurements.
The PenGPT feedback behind this document is archived at
[`../evidence/2026-12-15-progress-feedback/SKILL_FEEDBACK_progress.txt`](../evidence/2026-12-15-progress-feedback/SKILL_FEEDBACK_progress.txt).

A blocking render is not a frozen host. The host owns the UI thread and the
render thread; the plug-in only asks the host to show a bar and polls the host's
stop flag. A render that takes 23-56 s and shows neither is a defect the user
sees as a hang **[B]**.

---

## 1. Two designs, and who owns the UI

The host separates its interactive UI from the work of `render()`. The OpenFX
thread-safety specification describes an interactive (main) thread and one or
more render threads, and says a main thread should abort a linked render thread
when a parameter that affects the effect changes. That is why a blocking render
can still show a moving bar and a Cancel button: the host runs the UI, the
plug-in runs `render()`.

**The plug-in does not create a UI thread and does not draw the bar.** It calls
the host's suite from inside `render()` on the host's render thread; the host
marshals the update to its own UI. Do not call UI code, create windows, show a
dialog or write a parameter from the render thread.

| Design | What `render()` does | How progress and stop work |
|---|---|---|
| **Blocking render** | Runs the whole generation on the host's render thread | `progressStart` / `progressUpdate` / `progressEnd` and `abort()` are called inside `render()`. The host shows the bar and its Cancel button. This is the simple, correct path for a synchronous effect. |
| **Background worker** | Returns at once with a placeholder or the last result; a thread owned by the plug-in generates | The worker has no render thread and must **not** call the progress suite or `abort()`. Report work through the output itself (an in-frame indicator) and ask for another frame through a mechanism the host supports. Shared state between the worker and `render()` needs its own lock. |

Background mode is a different design, not a missing feature. If the plug-in
returns early and generates on its own worker, progress comes from the frame and
a repaint request; the host progress suite is not available there.

**One active bar per instance.** `progressStart` has the precondition "there is
no currently ongoing progress display for this instance" **[V]**
(`ofxProgress.h`). A plug-in declared `kOfxImageEffectRenderInstanceSafe` has at
most one render per instance, so one bar is safe. A plug-in declared
`kOfxImageEffectRenderFullySafe` can get two renders on the same instance at
once; it must serialize the bar and the callback state, or skip progress on the
second render rather than call `progressStart` while one is open. The fake host
records a start-while-active as a protocol violation, but the multi-render
serialization itself is design guidance here, not a measured result.

---

## 2. Fetch the suite, then run one bar

### Fetch V2, then V1; the suite is optional

`OfxProgressSuite` is optional. Fetch version 2 first, then version 1, and treat
a null pointer as "no progress, keep rendering" **[V]** (`ofxProgress.h`). The
OFX Support library does this for you: `OFX::ImageEffect::progressStart(label,
messageid)` tries `OfxProgressSuiteV2`, falls back to `OfxProgressSuiteV1`, and
does nothing when neither exists **[V]** (`ofxsImageEffect.cpp`). Raw C code
must do the same fetch and keep the pointer.

V1 takes `(effect, label)`. V2 adds a message id for internationalisation:
`(effect, message, messageid)`. Support both; a host may offer either.

### Start one bar per fresh blocking render

Call `progressStart` just before the slow work, after deciding this render has
real work to do. A cache hit, an identity render and the background path open no
bar. The label is short UTF-8 text that names the task, not a frame number or a
file path. In V2 give a stable reverse-DNS message id and keep it the same for
the same task so a host can localise it.

The template uses:

```cpp
progressStart("ONNX inference: rendering the frame",
              "com.ofxplugindeveloper.onnxinference.render");
```

### Update once per real work unit, monotonically, ending at 1.0

Call `progressUpdate` after a real chunk of work, with the fraction done from
0.0 to 1.0. Do not invent a timer or sleep to make the bar move: a timer makes
Cancel look functional when it does not stop the work. The last update is 1.0.
The fake host asserts that updates are finite, inside 0..1, monotonic and end at
1.0 **[V]**.

### End exactly once on every exit

Use an RAII guard around the work so a normal return, an exception and a stop
all call `progressEnd()` once. Do not call `progressUpdate` after `progressEnd`;
the header states that postcondition **[V]**. If `progressStart` failed, do not
call update or end: the Support library tracks `_progressStartSuccess` and
suppresses both, and raw code should track the same flag. A failed start is not
a reason to fail the render; finish the work without a bar.

---

## 3. Cancel and host abort are two signals

### `kOfxStatReplyNo` is the user's Cancel

`progressUpdate` returns:

- `kOfxStatOK`: continue.
- `kOfxStatReplyNo`: the user pressed Cancel; stop the work.
- any other status: no update is possible; finish the render, do not crash.

With the OFXS wrapper, `progressUpdate()` returns `false` only for
`kOfxStatReplyNo`; it returns `true` when no suite exists or `progressStart`
failed, so it is safe to call unconditionally after the start call **[V]**
(`ofxsImageEffect.cpp`). Do not throw `kOfxStatReplyNo` or treat it as a suite
failure.

### `abort()` is separate, and must be polled

`OfxImageEffectSuiteV1::abort(instance)` is not part of the progress suite. It
returns 0 to continue and 1 to stop **[V]** (`ofxImageEffect.h`). A host uses it
when the user moves a slider, changes a prompt or otherwise invalidates the
render. Poll it at the same work boundaries where `progressUpdate` is called, so
a stop happens within one unit rather than after the whole page.

Both signals take the same clean-stop path. In the template the poll is
`cancelled || abort()`, and a Cancel sets `cancelled` from the update callback;
the next boundary throws `RenderCancelled`.

---

## 4. A stop is not an error dialog

On abort or Cancel:

- log one line, for example `render stopped at the request of the host`;
- throw `kOfxStatFailed` with **no OFX error message**, so the host does not pop
  an error dialog for a user stop;
- write nothing to a cache or store, and do not memoise the failure;
- clear per-render state, so the next frame with the same parameters generates
  again from scratch;
- do not publish a partial result as if it were complete.

A cancelled page is not a failed page. Memoising it makes the next render
silently reuse an empty result until the prompt changes. The fake-host scenario
checks that a stopped render sends no new message, writes no parameter, leaves
the destination exactly as the last full render left it, and that the next render
produces the whole frame again **[V]**.

---

## 5. Traps

- **`abort()` is in `OfxImageEffectSuiteV1`.** It is not part of the progress
  suite, which only has start, update and end.
- **`kOfxStatReplyNo` is a Cancel, not a suite failure.** Stop gracefully and
  regenerate on the next frame.
- **Do not write a parameter, show a window or run a message dialog from the
  render callback.** The stop path returns `kOfxStatFailed` with no message.
- **Do not keep a failed-result memo for an aborted render.** A cancelled render
  is not a failed render.
- **Do not hold a lock across a host callback** (`progressStart`,
  `progressUpdate`, `progressEnd`, `abort`). A main-thread action can run
  alongside a render thread; keeping locks out of these call sites avoids an
  avoidable deadlock path. This is design guidance, not a measured failure here.
- **Background mode is a different design.** Do not call the host progress suite
  from a worker that has no render thread.
- **No fake animation.** Update on real work, not on a timer.
- **Labels and ids.** Short UTF-8 label, no paths or changing numbers; stable
  reverse-DNS id in V2.
- **Clear callback state per render, not per instance.** A second render starts
  after the first threw or returned; reset the cancelled flag every time, or an
  aborted render poisons the next one.
- **`FullySafe` needs serialization.** One bar per instance; serialize it or
  skip progress on the concurrent render.
- **A failed `progressStart` still renders.** Suppress update and end, and do
  not fail the frame because the bar is unavailable.

---

## 6. Shape of the code

The ONNX template is the worked example. `AiCore::RunWhole` and
`AiCore::RunTiled` take two optional callbacks: an abort poll and a 0..1
progress update. They poll before each work unit and call progress after it,
ending at 1.0. The OFX wrapper owns the bar and the clean stop:

```cpp
// inside render(), blocking path, after deciding this frame needs inference
progressStart("ONNX inference: rendering the frame",
              "com.ofxplugindeveloper.onnxinference.render");
struct ProgressEndGuard {
    InferencePlugin* plugin;
    ~ProgressEndGuard() { plugin->progressEnd(); }
} progressEndGuard{this};

bool cancelled = false;
const AbortPoll shouldAbort = [this, &cancelled] {
    return cancelled || abort();                 // OfxImageEffectSuite abort()
};
const ProgressUpdate onProgress = [this, &cancelled] (double fraction) {
    if (!progressUpdate(fraction)) cancelled = true;  // false == kOfxStatReplyNo
};

try {
    RunTiled(*runner, ..., shouldAbort, onProgress);
    if (cancelled || abort()) throw RenderCancelled();
    // unpack and write the frame only after the work completed
} catch (const RenderCancelled&) {
    OFX::Log::print("%s: render stopped at the request of the host", kPluginName);
    OFX::throwSuiteStatusException(kOfxStatFailed);   // no message, no cache
} catch (const std::exception& e) {
    // a real model failure: report it
}
```

`RenderCancelled` is a distinct exception type so the wrapper can tell a user
stop from a model failure. The guard closes the bar during unwinding on every
path. The callback state is local to the render, so an aborted frame cannot
poison the next one.

---

## 7. Testing it with the fake host

The fake host serves `OfxProgressSuiteV1` **only**; a fetch of version 2 returns
null, so the V1 fallback is the path under test **[V]**. It records start calls,
successful starts, ends, the label and every update value, and it counts every
`abort()` poll. It also reports a protocol violation for a start while a bar is
active, or an update or end with no bar open.

The contract harness option is `--progress LABEL`. It runs the normal render
first, then the stop paths, all against the same instance:

| Check | What it proves |
|---|---|
| one bar, exact label, updates inside 0..1 ending at 1.0, one close | the successful lifecycle |
| `setAbortAfter(2)`: 3 polls, `kOfxStatFailed`, bar closed once, fewer updates than the full render | host abort stops at a work boundary |
| no new message, no parameter write, no protocol violation after the abort | a stop is not an error and does not mutate the node |
| the destination is unchanged after the abort | no partial frame was published |
| abort off: the same frame renders again and matches the full frame | no cache or failure memo survived |
| `setProgressCancel(true)`: `kOfxStatFailed` after one update, bar closed once | `kOfxStatReplyNo` is Cancel |
| the destination is unchanged after the Cancel | no partial frame was published |
| retry after Cancel: full frame again | the cancelled state was per render |
| `failNextProgressStart()`: render succeeds, 0 starts, 0 ends, 0 updates | a failed start does not fail the frame |

Run it from the ONNX template:

```bash
ONNX_MODEL_PATH=models/test_conv.onnx \
  build/contract_test build/bundle/OnnxInference.ofx.bundle/Contents/Win64/OnnxInference.ofx \
  --id com.ofxplugindeveloper.onnxinference \
  --param tileSize:int --param halo:int \
  --clip Source --clip Output --size 64x48 \
  --set halo=2 --set tileSize=16 \
  --set-status-only --concurrency-threads 0 \
  --progress "ONNX inference: rendering the frame" \
  --host-profile resolve
```

`tileSize=16` with a 64x48 frame gives 12 tiles, so the bar has multiple real
work units; `--set-status-only` skips the gain comparison because this run is
about the bar and the stop paths, not the pixels. The harness runs two full
cycles, so both cycles must pass the same checks. The template's
`test/run-tests.sh` and `test/test.bat` run this scenario as part of their host
contract stage.

What this does **not** prove: the real host's bar appearance, its Cancel button,
or the timing of an abort inside Resolve. Those are host behaviour, and the
fake host has no UI. The fake host also exercises V1 only; the V2 path is
covered by the Support library's fallback code, not by this scenario.

---

## 8. What is verified, and what is not

- **[V]** The header contract: `ofxProgress.h` start/update/end preconditions
  and status codes, and `OfxImageEffectSuiteV1::abort` returning 0 or 1.
- **[V]** The Support library's V2-then-V1 fetch and its
  `_progressStartSuccess` suppression of update and end after a failed start.
- **[V]** The fake-host scenario above, including both stop paths, the clean
  retry and the failed-start negative check. The log is
  [`../evidence/2026-12-15-progress/onnx-progress-contract.log`](../evidence/2026-12-15-progress/onnx-progress-contract.log).
- **[V]** The ONNX template's progress reporting and abort polling, through the
  fake host only. No real host was driven for this document.
- **[B]** PenGPT's report from Resolve Studio 21.2 on Windows: the bar is
  visible and updates, a Cancel and a host abort both stop the page, and the
  next render regenerates it. Its full gate was 910 PASS, 0 FAIL, 0 warnings.
  The exact appearance, Cancel button and abort timing inside Resolve were not
  independently reproduced here.
- **[V]** Resolve 21.2.1.7 answered a non-null progress suite pointer in the
  2026-12-04 host dump; the dump did **not** record which suite version it
  offers (`host-resolve.md` §2.10). Supporting both versions is correct either
  way.
- **Not verifiable in this repository:** `FullySafe` progress serialization
  across two concurrent renders of one instance, because no template declares
  `FullySafe` and the fake host does not schedule concurrent renders of one
  instance for it; the V2 call path, because the fake host serves V1 only and no
  host offering V2 was available; the background-worker design, because no
  template uses a worker; and a real host's visual bar, Cancel button or abort
  timing, because the fake host has no UI. The failed `progressStart` check is
  measured here, although PenGPT listed it only as a recommendation.
