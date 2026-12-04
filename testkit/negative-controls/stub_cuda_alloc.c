/* SPDX-License-Identifier: BSD-3-Clause
 *
 * Device-allocation control: the answer to a failed allocation, in the plug-in.
 *
 * The harness can already see a plug-in's status for a byte destination it
 * refuses. What no control exercised is the status a plug-in owes when the
 * *device* cannot hold its images: `kOfxStatGPUOutOfMemory` (ofxGPURender.h,
 * 1001), with the reason in the log rather than a silent failure.
 *
 * This stub simulates the allocation, and says so: it links no CUDA runtime, and
 * `stub_cuda_malloc` has the shape and the failure of the first `cudaMalloc` a
 * plug-in makes - an allocation that cannot succeed. The control therefore runs
 * on every push, on a machine with no device and no toolkit, and asserts the
 * plug-in-side answer and the harness's status check. What it does not prove is
 * the driver path: a real `cudaMalloc` failing, and the template's mapping of
 * it, stay with the CUDA rows (45, 46, 62), which need the toolkit and a
 * device.
 *
 * -DSILENT is the fault: no log line, and kOfxStatErrUnknown instead of the
 * GPU status. A silent failure is the wrong answer even when a host happens to
 * cope with it, so the pair is what makes the good build mean something.
 *
 * The render is a multiply like every other control's: a plug-in with no model
 * and no spatial awareness, so nothing but the allocation can make it fail.
 */
#include <stdio.h>
#include <string.h>

#include "ofxCore.h"
#include "ofxImageEffect.h"
#include "ofxGPURender.h" /* kOfxStatGPUOutOfMemory, kOfxImageEffectPropCPURenderSupported */
#include "ofxParam.h"
#include "ofxProperty.h"

#if defined(SILENT)
#define PLUGIN_ID "com.testkit.negative.cudaallocsilent"
#else
#define PLUGIN_ID "com.testkit.control.cudaalloc"
#endif

/* The two answers the simulated runtime gives, spelled like the cudaError_t
 * values a plug-in compares against. */
#define TESTKIT_CUDA_SUCCESS 0
#define TESTKIT_CUDA_OUT_OF_MEMORY 2

static OfxHost* g_host = 0;
static const OfxPropertySuiteV1* g_props = 0;
static const OfxParameterSuiteV1* g_params = 0;
static const OfxImageEffectSuiteV1* g_effects = 0;

static void setHost(OfxHost* host) { g_host = host; }

static void fetchSuites(void)
{
  if (!g_host) return;
  if (!g_props) {
    g_props = (const OfxPropertySuiteV1*)g_host->fetchSuite(g_host->host, kOfxPropertySuite, 1);
  }
  if (!g_params) {
    g_params = (const OfxParameterSuiteV1*)g_host->fetchSuite(g_host->host,
                                                              kOfxParameterSuite, 1);
  }
  if (!g_effects) {
    g_effects = (const OfxImageEffectSuiteV1*)g_host->fetchSuite(g_host->host,
                                                                kOfxImageEffectSuite, 1);
  }
}

/* The first allocation a plug-in makes, and it fails. */
static int stub_cuda_malloc(void** out, size_t bytes)
{
  (void)bytes;
  if (out) *out = 0;
  return TESTKIT_CUDA_OUT_OF_MEMORY;
}

static OfxStatus render(void* handle, OfxPropertySetHandle inArgs)
{
  double time = 0.0;
  int window[4] = {0, 0, 0, 0};
  double gain = 1.0;
  OfxParamHandle gainParam = 0;

  g_props->propGetDouble(inArgs, kOfxPropTime, 0, &time);
  g_props->propGetIntN(inArgs, kOfxImageEffectPropRenderWindow, 4, window);

  /* The destination image a host of this control would allocate on the device:
   * 64 x 4 x 1024 x 1024 bytes is what the multiplication would fill. */
  void* deviceBlock = 0;
  const int alloc = stub_cuda_malloc(&deviceBlock, (size_t)64 * 4 * 1024 * 1024);
  if (alloc != TESTKIT_CUDA_SUCCESS) {
#ifdef SILENT
    /* The fault: nothing said, and a status the host has no meaning for. */
    return kOfxStatErrUnknown;
#else
    fprintf(stderr, "cuda alloc failed: cudaErrorMemoryAllocation -> "
                    "kOfxStatGPUOutOfMemory\n");
    return kOfxStatGPUOutOfMemory;
#endif
  }

  if (g_params->paramGetHandle((OfxParamSetHandle)handle, "gain", &gainParam, 0) !=
          kOfxStatOK ||
      !gainParam) {
    return kOfxStatFailed;
  }
  if (g_params->paramGetValueAtTime(gainParam, time, &gain) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  const float scale = (float)gain;

  OfxImageClipHandle srcClip = 0;
  OfxImageClipHandle dstClip = 0;
  OfxPropertySetHandle srcProps = 0;
  OfxPropertySetHandle dstProps = 0;
  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle,
                               kOfxImageEffectSimpleSourceClipName, &srcClip, 0) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle, kOfxImageEffectOutputClipName,
                               &dstClip, 0) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetImage(srcClip, time, 0, &srcProps) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetImage(dstClip, time, 0, &dstProps) != kOfxStatOK) {
    g_effects->clipReleaseImage(srcProps);
    return kOfxStatFailed;
  }

  void* srcData = 0;
  void* dstData = 0;
  int srcRowBytes = 0;
  int dstRowBytes = 0;
  int sb[4] = {0, 0, 0, 0};
  int db[4] = {0, 0, 0, 0};
  g_props->propGetPointer(srcProps, kOfxImagePropData, 0, &srcData);
  g_props->propGetInt(srcProps, kOfxImagePropRowBytes, 0, &srcRowBytes);
  g_props->propGetIntN(srcProps, kOfxImagePropBounds, 4, sb);
  g_props->propGetPointer(dstProps, kOfxImagePropData, 0, &dstData);
  g_props->propGetInt(dstProps, kOfxImagePropRowBytes, 0, &dstRowBytes);
  g_props->propGetIntN(dstProps, kOfxImagePropBounds, 4, db);

  for (int y = window[1]; y < window[3]; ++y) {
    const float* in = (const float*)((const char*)srcData +
                                     (long long)(y - sb[1]) * srcRowBytes +
                                     (long long)(window[0] - sb[0]) * 16);
    float* out = (float*)((char*)dstData + (long long)(y - db[1]) * dstRowBytes +
                          (long long)(window[0] - db[0]) * 16);
    for (int x = window[0]; x < window[2]; ++x, in += 4, out += 4) {
      out[0] = in[0] * scale;
      out[1] = in[1] * scale;
      out[2] = in[2] * scale;
      out[3] = in[3];
    }
  }

  g_effects->clipReleaseImage(srcProps);
  g_effects->clipReleaseImage(dstProps);
  return kOfxStatOK;
}

static OfxStatus mainEntry(const char* action, const void* handle, OfxPropertySetHandle inArgs,
                           OfxPropertySetHandle outArgs)
{
  (void)outArgs;
  fetchSuites();

  if (strcmp(action, kOfxActionDescribe) == 0) {
    OfxPropertySetHandle props = (OfxPropertySetHandle)handle;
    g_props->propSetString(props, kOfxImageEffectPropSupportedContexts, 0,
                           kOfxImageEffectContextFilter);
    g_props->propSetString(props, kOfxImageEffectPluginRenderThreadSafety, 0,
                           kOfxImageEffectRenderInstanceSafe);
    g_props->propSetString(props, kOfxImageEffectPropCPURenderSupported, 0, "true");
    g_props->propSetString(props, kOfxImageEffectPropNoSpatialAwareness, 0, "true");
    return kOfxStatOK;
  }

  if (strcmp(action, kOfxImageEffectActionDescribeInContext) == 0) {
    OfxPropertySetHandle srcProps = 0;
    OfxPropertySetHandle dstProps = 0;
    g_effects->clipDefine((OfxImageEffectHandle)handle, kOfxImageEffectSimpleSourceClipName,
                          &srcProps);
    g_props->propSetString(srcProps, kOfxImageEffectPropSupportedComponents, 0,
                           kOfxImageComponentRGBA);
    g_props->propSetString(srcProps, kOfxImageEffectPropSupportedPixelDepths, 0,
                           kOfxBitDepthFloat);
    g_effects->clipDefine((OfxImageEffectHandle)handle, kOfxImageEffectOutputClipName, &dstProps);
    g_props->propSetString(dstProps, kOfxImageEffectPropSupportedComponents, 0,
                           kOfxImageComponentRGBA);
    g_props->propSetString(dstProps, kOfxImageEffectPropSupportedPixelDepths, 0,
                           kOfxBitDepthFloat);
    OfxPropertySetHandle gain = 0;
    if (g_params->paramDefine((OfxParamSetHandle)handle, kOfxParamTypeDouble, "gain", &gain) ==
            kOfxStatOK &&
        gain) {
      g_props->propSetDouble(gain, kOfxParamPropDefault, 0, 1.0);
    }
    return kOfxStatOK;
  }

  if (strcmp(action, kOfxImageEffectActionRender) == 0) {
    return render((void*)handle, inArgs);
  }

  return kOfxStatOK;
}

static OfxPlugin plugin = {
  kOfxImageEffectPluginApi, 1, PLUGIN_ID, 1, 0, setHost, mainEntry
};

int OfxGetNumberOfPlugins(void) { return 1; }

OfxPlugin* OfxGetPlugin(int nth)
{
  return nth == 0 ? &plugin : 0;
}
