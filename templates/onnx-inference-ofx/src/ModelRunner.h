// SPDX-License-Identifier: BSD-3-Clause
//
// One ONNX Runtime session, hidden behind a pimpl so that nothing else in the
// plug-in has to include onnxruntime_cxx_api.h (or agree with it about ABI).
//
// Design rules, each with a reason:
//
//  * The session is created once and reused for every render. Creating a
//    session parses the graph, resolves the execution provider and allocates
//    arenas; doing that per frame is the single largest avoidable cost in an
//    inference plug-in.
//  * `intraThreads` is explicit and defaults to 1. ONNX Runtime's default is 0,
//    which means "one thread per physical core" per session. OFX hosts call
//    render() on several threads at once, so the default multiplies the host's
//    thread count by the core count and oversubscribes the machine.
//  * Run() is called concurrently from host render threads. ORT documents that
//    several threads may call Run() on one session; kernels are stateless. The
//    guard rail is that this class keeps no per-call state.
//  * The CUDA execution provider is requested first, the CPU session is the
//    silent fallback. This is ORT's own device, not the host's render stream:
//    the frame stays in host memory, kOfxImageEffectPropCudaEnabled stays
//    false, and no device pointer is ever asked for. Provider and reason are
//    reported so the plug-in can show them - a fallback nobody sees is a 25x
//    slowdown that looks like a working frame.
//  * On Windows the bundle's CUDA DLLs are preloaded only where the host does
//    not already own that base name: an import resolves by base name, so a
//    second copy of cudnn64_9.dll next to the host's puts two minor versions in
//    one process. cuFFTW is skipped - the provider never imports it, and loading
//    it is what took the whole GPU path down (references/onnx-and-tensorrt.md section 4).
//  * The provider label names the thread count and, on Windows, whether the CUDA
//    stack is the bundle's or the host's: the only evidence that a setting
//    reached the session.
//  * The CUDA branch has run inside Resolve (2026-11-27: verification-matrix.tsv
//    rows 15-17, the four-file provider-only bundles and the imported-project
//    route, label `all nodes on CUDA`), never with a host-supplied CUDA stream:
//    the frame stays in host memory and no device pointer is asked for. Still
//    unmeasured: a second GPU and driver, a host other than Resolve, and a
//    provider that fails to load. See references/ai-architectures-and-runtimes.md
//    section 5 for the list.

#ifndef AIOFX_MODEL_RUNNER_H
#define AIOFX_MODEL_RUNNER_H

#include <memory>
#include <map>
#include <string>
#include <vector>

namespace aiofx {

/// What a caller asks a session for: which provider, which arithmetic, and how
/// many threads. The process-wide registry keys on all of it, because a session
/// is not interchangeable across these: a CPU session handed to a caller that
/// asked for the device is a different picture quality of answer (25x the clock),
/// and a tf32 session handed to a caller that needs fp32 rounding is a different
/// number, not a slower frame.
///
/// `provider` is "auto" (the device when it loads, the CPU otherwise - the
/// template's default) or "cpu" (skip the device attempt). `precision` is "fp32"
/// (tf32 off, this template's default, see AppendCudaProvider) or "tf32"; it only
/// changes the CUDA branch, and on the CPU path it still separates the keys.
struct SessionRequest {
    std::string provider = "auto";
    std::string precision = "fp32";
    int intraThreads = 1;
    /// Turns on ORT's profiler for this session, so a test can read back which
    /// execution provider each node really ran on instead of trusting the label.
    /// Off by default: the trace is written per run and costs time and a file.
    bool profile = false;
};

class ModelRunner
{
public:
    /// Loads `modelPath`. Throws std::runtime_error with the ORT message on
    /// failure (missing file, unsupported op, provider unavailable).
    ModelRunner(const std::string& modelPath, const SessionRequest& request);
    ~ModelRunner();

    ModelRunner(const ModelRunner&) = delete;
    ModelRunner& operator=(const ModelRunner&) = delete;

    /// Planar float32 NCHW, [1, channels, height, width] in and out.
    /// `input` and `output` must each hold channels*height*width floats.
    /// Thread-safe: no state is kept between calls. Throws when the model takes
    /// more than one input: use the plane overload for those.
    void Run(const float* input, int channels, int height, int width, float* output);

    /// Every input at once, one planar plane each: `inputs[i]` holds
    /// `InputChannels(i)` * height * width floats, and the order is the model's
    /// input order. The output is still one tensor of the image's shape.
    void Run(const std::vector<const float*>& inputs, int height, int width, float* output);

    /// Input channel count the model was exported with (3 for the template).
    int InputChannels() const;

    /// How many tensors the model takes. 1 is the ordinary case; 2 is an image
    /// plus a single-channel mask, which is what a LaMa-shaped graph wants.
    int InputCount() const;

    /// Channel count of input `index` (0 is the image). Throws for an index the
    /// model does not have, so a caller cannot silently ask the mask how many
    /// channels it has on a one-input model.
    int InputChannels(int index) const;

    /// How many node events each execution provider logged in the last Run(),
    /// keyed by the name the trace uses ("CPUExecutionProvider",
    /// "CUDAExecutionProvider", ...). Empty unless `request.profile` was set.
    ///
    /// This exists to check a label rather than to describe performance: a
    /// session that silently fell back to the CPU EP still renders the right
    /// pixels, so the only place the fallback is visible is a per-node answer
    /// from the runtime itself. Counting *node* events, not engines, is the
    /// point - one CPU engine can serve four nodes that never left it.
    const std::map<std::string, int>& ProviderEvents() const;

    const std::string& InputName() const;
    const std::string& OutputName() const;

    /// The provider the session was created with, the thread count, and - when
    /// CUDA was granted - which arithmetic it runs and what the fallback probe
    /// found: "CUDA (device 0, 1 thread, host CUDA stack, tf32 off, all nodes on
    /// CUDA)" (the preload part is Windows only), "... , nodes left on CPU)" when
    /// a node could not be placed, "CPU (1 thread)" otherwise.
    const std::string& Provider() const;

    /// Why the session is not entirely on the device: the runtime's own first
    /// line, clipped - the failed provider request, or the node the probe could
    /// not place. Empty when every node ran on CUDA.
    const std::string& ProviderReason() const;

private:
    struct Impl;
    std::unique_ptr<Impl> _impl;
};

/// A session shared by every instance that asks for the same model, provider,
/// precision, thread count and profiling mode. Process-wide: the first caller creates it, later ones get the same
/// session, and it is destroyed when the last holder lets go.
///
/// Why: a host timeline can carry several copies of one node, and a
/// per-instance session parses the graph, resolves the provider and allocates
/// the arenas once per copy - a 201 MB model in three instances costs three of
/// them. The other side of the same policy has to be stated with the pattern:
/// while one instance lives, the session's memory is not released at the end
/// of a render, which is the opposite of what a host's per-frame lifecycle
/// suggests.
///
/// `created` (optional) reports whether this call built the session, so a
/// caller can log "loaded" once and "reusing" afterwards.
std::shared_ptr<ModelRunner> AcquireSharedRunner(const std::string& modelPath,
                                                 const SessionRequest& request,
                                                 bool* created = nullptr);

} // namespace aiofx

#endif // AIOFX_MODEL_RUNNER_H
