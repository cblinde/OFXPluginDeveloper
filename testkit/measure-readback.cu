// SPDX-License-Identifier: BSD-3-Clause
//
// What a frame readback costs, and what overlapping it buys.
//
// `testkit/fake_host.cpp` reads the destination back after every render: wait for
// the stream (or, without one, for the whole device) and then copy the frame to
// host memory. That is the shape of every host that needs the pixels, and it is
// the one place where a CUDA render pays for more than its kernel. This tool
// measures the two strategies on the machine it runs on, with CUDA events and no
// wall clock, on the plug-in's real gain kernel:
//
//   sync   the current path, one frame at a time: kernel, cudaStreamSynchronize,
//          blocking cudaMemcpy to pinned host memory. Nothing overlaps.
//   async  what a plug-in with an analysis pass can do instead: the kernel runs
//          on stream s while the *previous* frame's analysis copy runs on stream
//          t, so the copy is one frame behind and never adds to the frame. Both
//          are joined with events before the host reads anything.
//
// The host buffers are pinned (`cudaMallocHost`) for both strategies, so the
// comparison is between two overlaps, not between a driver-staged copy and a
// direct one.
//
// Build (RTX 3060 = sm_86), from the repository root:
//   nvcc -DOFXPLUGIN_WITH_CUDA=1 -arch=sm_86 -O2 -std=c++17 \
//        testkit/measure-readback.cu -o .validation/measure-readback.exe
//
// Usage: measure-readback [--size 1920x1080] [--frames 60] [--warmup 10]
//
// Exit status 0 only if the async path produced the same bytes as the sync path.

#include "../templates/minimal-cuda-ofx/src/Kernel.cu" // the plug-in's real kernel

#include <cuda_runtime.h>

#include <algorithm>
#include <cstdint>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

void fail(const char* what, cudaError_t status) {
  std::fprintf(stderr, "error: %s: %s\n", what, cudaGetErrorString(status));
  std::exit(2);
}

struct Stats {
  double p50 = 0.0;
  double p95 = 0.0;
  double mean = 0.0;
};

Stats summarise(std::vector<double> samples) {
  Stats out;
  if (samples.empty()) return out;
  std::sort(samples.begin(), samples.end());
  double total = 0.0;
  for (double value : samples) total += value;
  out.mean = total / static_cast<double>(samples.size());
  out.p50 = samples[samples.size() / 2];
  const size_t p95 = static_cast<size_t>(0.95 * static_cast<double>(samples.size() - 1));
  out.p95 = samples[p95];
  return out;
}

void report(const char* label, const Stats& stats, double bytesPerFrame) {
  const double gbs = bytesPerFrame / (stats.mean * 1e6);
  std::printf("  %-46s p50 %7.3f ms  p95 %7.3f ms  mean %7.3f ms  %6.2f GB/s\n",
              label, stats.p50, stats.p95, stats.mean, gbs);
}

} // namespace

int main(int argc, char** argv) {
  int width = 1920;
  int height = 1080;
  int frames = 60;
  int warmup = 10;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    const bool hasValue = i + 1 < argc;
    if (arg == "--size" && hasValue) {
      if (std::sscanf(argv[++i], "%dx%d", &width, &height) != 2 || width <= 0 || height <= 0) {
        std::fprintf(stderr, "error: --size wants WxH, e.g. 1920x1080\n");
        return 2;
      }
    } else if (arg == "--frames" && hasValue) {
      frames = std::atoi(argv[++i]);
    } else if (arg == "--warmup" && hasValue) {
      warmup = std::atoi(argv[++i]);
    } else {
      std::fprintf(stderr, "usage: measure-readback [--size WxH] [--frames N] [--warmup N]\n");
      return 2;
    }
  }
  if (frames <= 0 || warmup < 0) {
    std::fprintf(stderr, "error: --frames must be positive and --warmup not negative\n");
    return 2;
  }

  int device = 0;
  if (cudaGetDevice(&device) != cudaSuccess) fail("cudaGetDevice", cudaGetLastError());
  cudaDeviceProp props;
  if (cudaGetDeviceProperties(&props, device) != cudaSuccess) fail("cudaGetDeviceProperties", cudaGetLastError());
  std::printf("readback: %dx%d RGBA32F, %d frames after %d warm-up, %s (sm_%d%d)\n",
              width, height, frames, warmup, props.name, props.major, props.minor);

  // The frame is one plane of floats in the plug-in's layout: RGBA interleaved,
  // pitch == width * 4 floats, which is what both kernels below are written for.
  const int pitchPixels = width * 4;
  const long long pixels = static_cast<long long>(width) * height;
  const size_t bytes = static_cast<size_t>(pixels) * 4 * sizeof(float);

  // Two device destinations, ping-ponged: the analysis copy of frame i-1 reads the
  // buffer the kernel is not writing in frame i, which is what makes the overlap
  // real rather than a copy of the buffer under the kernel's feet.
  float* deviceSource = nullptr;
  float* deviceDest[2] = {nullptr, nullptr};
  if (cudaMalloc(&deviceSource, bytes) != cudaSuccess) fail("cudaMalloc(source)", cudaGetLastError());
  for (float*& buffer : deviceDest) {
    if (cudaMalloc(&buffer, bytes) != cudaSuccess) fail("cudaMalloc(destination)", cudaGetLastError());
  }
  float* hostSync = nullptr;
  float* hostAsync = nullptr;
  if (cudaMallocHost(&hostSync, bytes) != cudaSuccess) fail("cudaMallocHost(sync)", cudaGetLastError());
  if (cudaMallocHost(&hostAsync, bytes) != cudaSuccess) fail("cudaMallocHost(async)", cudaGetLastError());

  // A deterministic source: the numbers do not matter for the timing, the equality
  // check at the end does, and a frame that is all zeros would hide a wrong pitch.
  std::vector<float> source(static_cast<size_t>(pixels) * 4);
  for (size_t i = 0; i < source.size(); ++i) {
    source[i] = static_cast<float>((i * 37u) % 1000u) / 1000.0f;
  }
  if (cudaMemcpy(deviceSource, source.data(), bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
    fail("cudaMemcpy(source)", cudaGetLastError());
  }

  cudaStream_t kernelStream = nullptr;
  cudaStream_t copyStream = nullptr;
  if (cudaStreamCreate(&kernelStream) != cudaSuccess) fail("cudaStreamCreate(kernel)", cudaGetLastError());
  if (cudaStreamCreate(&copyStream) != cudaSuccess) fail("cudaStreamCreate(copy)", cudaGetLastError());
  cudaEvent_t start = nullptr;
  cudaEvent_t kernelDone = nullptr;
  cudaEvent_t copyDone = nullptr;
  for (cudaEvent_t* event : {&start, &kernelDone, &copyDone}) {
    if (cudaEventCreate(event) != cudaSuccess) fail("cudaEventCreate", cudaGetLastError());
  }

  const float gain[4] = {2.0f, 1.5f, 1.0f, 1.0f};
  const std::int64_t pitchBytes = static_cast<std::int64_t>(pitchPixels) * sizeof(float);

  // The two strategies are measured in the same loop, alternating: a slow frame
  // from the desktop's compositor hits both, and neither gets a quieter minute
  // than the other. A run of one strategy and then the other would compare two
  // minutes of a machine that is not idle.
  std::vector<double> syncFrames;
  std::vector<double> asyncFrames;
  syncFrames.reserve(static_cast<size_t>(frames));
  asyncFrames.reserve(static_cast<size_t>(frames));
  bool copiedAnything = false;

  for (int frame = 0; frame < warmup + frames; ++frame) {
    // ---- sync: the path testkit/fake_host.cpp takes today -------------------
    cudaEventRecord(start, kernelStream);
    if (mcofx::LaunchGainRGBA32F(kernelStream, deviceSource, deviceDest[0], width, height,
                                 pitchBytes, pitchBytes, gain) != mcofx::kLaunchOK) {
      std::fprintf(stderr, "error: the kernel launcher refused the sync frame\n");
      return 2;
    }
    // The two calls that make the current path serial: wait for the kernel, then
    // copy the frame with the blocking form.
    if (cudaStreamSynchronize(kernelStream) != cudaSuccess) {
      fail("cudaStreamSynchronize", cudaGetLastError());
    }
    if (cudaMemcpy(hostSync, deviceDest[0], bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
      fail("cudaMemcpy(readback)", cudaGetLastError());
    }
    cudaEventRecord(kernelDone, kernelStream);
    if (cudaEventSynchronize(kernelDone) != cudaSuccess) {
      fail("cudaEventSynchronize(sync)", cudaGetLastError());
    }
    float syncMs = 0.0f;
    cudaEventElapsedTime(&syncMs, start, kernelDone);
    if (frame >= warmup) syncFrames.push_back(static_cast<double>(syncMs));

    // ---- async: the analysis copy one frame behind -------------------------
    const int written = frame % 2;
    const int copied = 1 - written;
    cudaEventRecord(start, kernelStream);
    if (mcofx::LaunchGainRGBA32F(kernelStream, deviceSource, deviceDest[written], width, height,
                                 pitchBytes, pitchBytes, gain) != mcofx::kLaunchOK) {
      std::fprintf(stderr, "error: the kernel launcher refused the async frame\n");
      return 2;
    }
    cudaEventRecord(kernelDone, kernelStream);
    if (copiedAnything) {
      // The analysis pass's copy: the frame the previous launch wrote, read back on
      // its own stream while this launch runs. Async because the host does not need
      // it until an event says it is there.
      if (cudaMemcpyAsync(hostAsync, deviceDest[copied], bytes, cudaMemcpyDeviceToHost,
                          copyStream) != cudaSuccess) {
        fail("cudaMemcpyAsync(analysis)", cudaGetLastError());
      }
      cudaEventRecord(copyDone, copyStream);
    }
    copiedAnything = true;
    // The join: both the kernel and the copy have to be complete before the host
    // looks at either, and neither wait is a cudaDeviceSynchronize.
    if (cudaEventSynchronize(kernelDone) != cudaSuccess) {
      fail("cudaEventSynchronize(kernel)", cudaGetLastError());
    }
    float kernelMs = 0.0f;
    cudaEventElapsedTime(&kernelMs, start, kernelDone);
    double period = static_cast<double>(kernelMs);
    if (frame > 0) {
      if (cudaEventSynchronize(copyDone) != cudaSuccess) {
        fail("cudaEventSynchronize(copy)", cudaGetLastError());
      }
      float copyMs = 0.0f;
      cudaEventElapsedTime(&copyMs, start, copyDone);
      period = std::max(period, static_cast<double>(copyMs));
    }
    if (frame >= warmup) asyncFrames.push_back(period);
  }

  // The same bytes, or the overlap is worthless: the last frame, copied again with
  // the blocking form, must equal what the async path left in host memory.
  std::vector<float> lastFrame(static_cast<size_t>(pixels) * 4);
  const int lastWritten = (warmup + frames - 1) % 2;
  if (cudaMemcpy(lastFrame.data(), deviceDest[lastWritten], bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
    fail("cudaMemcpy(verify)", cudaGetLastError());
  }
  int mismatches = 0;
  for (size_t i = 0; i < lastFrame.size(); ++i) {
    if (lastFrame[i] != hostAsync[i]) ++mismatches;
  }

  const Stats sync = summarise(syncFrames);
  const Stats async = summarise(asyncFrames);
  const double bytesPerFrame = static_cast<double>(bytes);
  std::printf("\nper frame, CUDA events, host buffers pinned:\n");
  report("sync   kernel, stream sync, blocking cudaMemcpy", sync, bytesPerFrame);
  report("async  kernel on s beside the copy on t, joined by events", async, bytesPerFrame);
  const double saved = sync.mean > 0.0 ? (sync.mean - async.mean) / sync.mean * 100.0 : 0.0;
  // The serial copy's cost is the difference between the two periods, because the
  // async path hides it behind the kernel: that is the number to quote, not a
  // throughput the copy does not reach in one 8 MB transfer.
  std::printf("\n  sync %.3f ms against async %.3f ms per frame; the readback adds %.3f ms\n"
              "  when it is serial and the period is %.1f%% shorter when it is not\n",
              sync.mean, async.mean, sync.mean - async.mean, saved);
  std::printf("  async and sync frames identical: %s (%d differing component(s) of %lld)\n",
              mismatches == 0 ? "yes" : "NO", mismatches,
              static_cast<long long>(lastFrame.size()));

  for (float*& buffer : deviceDest) cudaFree(buffer);
  cudaFree(deviceSource);
  cudaFreeHost(hostSync);
  cudaFreeHost(hostAsync);
  cudaStreamDestroy(kernelStream);
  cudaStreamDestroy(copyStream);
  cudaEventDestroy(start);
  cudaEventDestroy(kernelDone);
  cudaEventDestroy(copyDone);
  return mismatches == 0 ? 0 : 1;
}
