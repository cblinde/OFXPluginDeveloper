/* SPDX-License-Identifier: BSD-3-Clause
 *
 * Temporal control: one plug-in source, one decision apart. The default build
 * reads its `gain` parameter with paramGetValueAtTime at kOfxPropTime, so a
 * frame at time 1 is the source times 2 once the host has keyed gain 1 -> 2 ->
 * 3. -DTIME_BLIND builds the fault: paramGetValue, the value at the current
 * settings, whatever time the host asked for.
 *
 * That is the whole point of the pair. A harness that drops the time - the
 * fake host itself did, `(void)time;` before references/testing-layers.md §11 - makes both
 * builds render the same frame at every time, and the time-aware build fails
 * the "the second frame differs from the first" check. A harness that honours
 * the time passes the aware build and fails the blind one, so the check is
 * neither satisfiable by a still nor red for everything.
 *
 * The render is a multiply, the same gain-like arithmetic the contract
 * harness's --set and --sequence comparisons assume: RGB times gain, alpha
 * copied. No spatial parameter, no tiles, no device: the fault under test is
 * the parameter read, and nothing else should be able to make it fail.
 *
 * -DNEIGHBOURS is the picture half, and it needs a host that serves more than
 * one frame: the plug-in fetches the source at t-1 and at t and writes their
 * mean, so the frame it produces can only be right if the two fetches returned
 * different pixels. -DTIME_BLIND with -DNEIGHBOURS fetches t twice, the fault a
 * host that ignored the time of a fetch made invisible: both fetches came back
 * with the same frame and the result looked plausible. The harness's
 * --temporal-neighbours checks grade that picture against the source times
 * (1 + t - 0.5).
 */
#include <math.h>
#include <string.h>

#include "ofxCore.h"
#include "ofxImageEffect.h"
#include "ofxGPURender.h" /* kOfxImageEffectPropCPURenderSupported */
#include "ofxParam.h"
#include "ofxProperty.h"

#if defined(PROJECT_PROBE)
#define PLUGIN_ID "com.testkit.control.projectprobe"
#elif defined(RANGE_PROBE)
#define PLUGIN_ID "com.testkit.control.rangeprobe"
#elif defined(NEIGHBOURS) && defined(NEIGHBOURS_FALLBACK)
#define PLUGIN_ID "com.testkit.control.neighboursfallback"
#elif defined(NEIGHBOURS) && defined(TIME_BLIND)
#define PLUGIN_ID "com.testkit.negative.neighbourblind"
#elif defined(NEIGHBOURS)
#define PLUGIN_ID "com.testkit.control.neighbours"
#elif defined(TIME_BLIND)
#define PLUGIN_ID "com.testkit.negative.timeblind"
#else
#define PLUGIN_ID "com.testkit.control.sequence"
#endif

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

#ifdef NEIGHBOURS
/* The picture control: the neighbour frame and the current one, averaged. The
 * two fetches are the only thing between an honest plug-in and a blind one, so
 * nothing else here can make the harness fail. */
static OfxStatus renderTwoFrames(void* handle, double time, const int window[4])
{
#ifdef TIME_BLIND
  const double other = time; /* the fault: the same frame asked for twice */
#else
  const double other = time - 1.0;
#endif
  OfxImageClipHandle srcClip = 0;
  OfxImageClipHandle dstClip = 0;
  OfxPropertySetHandle curProps = 0;
  OfxPropertySetHandle otherProps = 0;
  OfxPropertySetHandle dstProps = 0;
  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle,
                               kOfxImageEffectSimpleSourceClipName, &srcClip, 0) != kOfxStatOK ||
      !srcClip) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle, kOfxImageEffectOutputClipName,
                               &dstClip, 0) != kOfxStatOK ||
      !dstClip) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetImage(srcClip, time, 0, &curProps) != kOfxStatOK) return kOfxStatFailed;
  int otherIsCurrent = 0;
  if (g_effects->clipGetImage(srcClip, other, 0, &otherProps) != kOfxStatOK) {
#ifdef NEIGHBOURS_FALLBACK
    /* The fallback branch: a host that refuses another frame still gets the
     * current frame for both samples, and the render succeeds. */
    otherProps = curProps;
    otherIsCurrent = 1;
#else
    g_effects->clipReleaseImage(curProps);
    return kOfxStatFailed;
#endif
  }
  if (g_effects->clipGetImage(dstClip, time, 0, &dstProps) != kOfxStatOK) {
    g_effects->clipReleaseImage(curProps);
    g_effects->clipReleaseImage(otherProps);
    return kOfxStatFailed;
  }

  void* curData = 0;
  void* otherData = 0;
  void* dstData = 0;
  int curRowBytes = 0;
  int otherRowBytes = 0;
  int dstRowBytes = 0;
  int cb[4] = {0, 0, 0, 0};
  int ob[4] = {0, 0, 0, 0};
  int db[4] = {0, 0, 0, 0};
  g_props->propGetPointer(curProps, kOfxImagePropData, 0, &curData);
  g_props->propGetInt(curProps, kOfxImagePropRowBytes, 0, &curRowBytes);
  g_props->propGetIntN(curProps, kOfxImagePropBounds, 4, cb);
  g_props->propGetPointer(otherProps, kOfxImagePropData, 0, &otherData);
  g_props->propGetInt(otherProps, kOfxImagePropRowBytes, 0, &otherRowBytes);
  g_props->propGetIntN(otherProps, kOfxImagePropBounds, 4, ob);
  g_props->propGetPointer(dstProps, kOfxImagePropData, 0, &dstData);
  g_props->propGetInt(dstProps, kOfxImagePropRowBytes, 0, &dstRowBytes);
  g_props->propGetIntN(dstProps, kOfxImagePropBounds, 4, db);

  for (int y = window[1]; y < window[3]; ++y) {
    const float* cur = (const float*)((const char*)curData +
                                      (long long)(y - cb[1]) * curRowBytes +
                                      (long long)(window[0] - cb[0]) * 16);
    const float* prev = (const float*)((const char*)otherData +
                                       (long long)(y - ob[1]) * otherRowBytes +
                                       (long long)(window[0] - ob[0]) * 16);
    float* out = (float*)((char*)dstData + (long long)(y - db[1]) * dstRowBytes +
                          (long long)(window[0] - db[0]) * 16);
    for (int x = window[0]; x < window[2]; ++x, cur += 4, prev += 4, out += 4) {
      out[0] = (prev[0] + cur[0]) * 0.5f;
      out[1] = (prev[1] + cur[1]) * 0.5f;
      out[2] = (prev[2] + cur[2]) * 0.5f;
      out[3] = cur[3];
    }
  }

  g_effects->clipReleaseImage(curProps);
  if (!otherIsCurrent) g_effects->clipReleaseImage(otherProps);
  g_effects->clipReleaseImage(dstProps);
  return kOfxStatOK;
}
#endif

static OfxStatus render(void* handle, OfxPropertySetHandle inArgs)
{
  double time = 0.0;
  int window[4] = {0, 0, 0, 0};
  double gain = 1.0;
  OfxParamHandle gainParam = 0;

  g_props->propGetDouble(inArgs, kOfxPropTime, 0, &time);
  g_props->propGetIntN(inArgs, kOfxImageEffectPropRenderWindow, 4, window);

  if (g_params->paramGetHandle((OfxParamSetHandle)handle, "gain", &gainParam, 0) !=
          kOfxStatOK ||
      !gainParam) {
    return kOfxStatFailed;
  }
#ifdef TIME_BLIND
  /* The fault: the current value, not the value at the time this frame is for. */
  if (g_params->paramGetValue(gainParam, &gain) != kOfxStatOK) return kOfxStatFailed;
#else
  if (g_params->paramGetValueAtTime(gainParam, time, &gain) != kOfxStatOK) {
    return kOfxStatFailed;
  }
#endif
#ifdef NEIGHBOURS
  (void)gainParam;
  (void)gain;
  return renderTwoFrames(handle, time, window);
#endif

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
#ifdef RANGE_PROBE
  {
    OfxPropertySetHandle clipProps = 0;
    double range[2] = {0.0, 0.0};
    if (g_effects->clipGetPropertySet(srcClip, &clipProps) != kOfxStatOK || !clipProps ||
        g_props->propGetDoubleN(clipProps, kOfxImageEffectPropFrameRange, 2, range) != kOfxStatOK ||
        fabs(range[0] - (double)RANGE_FIRST) > 1e-9 ||
        fabs(range[1] - (double)RANGE_LAST) > 1e-9) {
      return kOfxStatFailed;
    }
  }
#endif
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

  /* Addressed from the published bounds, the way the SDK documents: the data
   * pointer is the first pixel of the bounds, not of the frame. The window is
   * the whole frame in this control, so no pixel outside the source is read. */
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
#ifdef NEIGHBOURS
    /* It reads a frame other than the one being rendered, so it has to say so. */
    g_props->propSetString(props, kOfxImageEffectPropTemporalClipAccess, 0, "true");
#endif
#ifdef PROJECT_PROBE
    g_props->propSetString(props, kOfxImageEffectPropTemporalClipAccess, 0, "true");
#endif
    return kOfxStatOK;
  }

#ifdef PROJECT_PROBE
  if (strcmp(action, kOfxActionCreateInstance) == 0) {
    OfxPropertySetHandle props = (OfxPropertySetHandle)handle;
    double extent[2] = {0.0, 0.0};
    double size[2] = {0.0, 0.0};
    double offset[2] = {1.0, 1.0};
    double par = 0.0;
    if (!props ||
        g_props->propGetDoubleN(props, kOfxImageEffectPropProjectExtent, 2, extent) != kOfxStatOK ||
        g_props->propGetDoubleN(props, kOfxImageEffectPropProjectSize, 2, size) != kOfxStatOK ||
        g_props->propGetDoubleN(props, kOfxImageEffectPropProjectOffset, 2, offset) != kOfxStatOK ||
        g_props->propGetDouble(props, kOfxImageEffectPropProjectPixelAspectRatio, 0, &par) != kOfxStatOK) {
      return kOfxStatFailed;
    }
    if (fabs(extent[0] - (double)PROJECT_W) > 1e-9 ||
        fabs(extent[1] - (double)PROJECT_H) > 1e-9 ||
        fabs(size[0] - (double)PROJECT_W) > 1e-9 ||
        fabs(size[1] - (double)PROJECT_H) > 1e-9 ||
        fabs(offset[0]) > 1e-9 || fabs(offset[1]) > 1e-9 ||
        fabs(par - (double)PROJECT_PAR) > 1e-9) {
      return kOfxStatFailed;
    }
  }
#endif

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
      /* Declared animatable, because that is what the control does with it: a
       * host keys it and the plug-in reads each frame's value. */
      g_props->propSetInt(gain, kOfxParamPropAnimates, 0, 1);
    }
    return kOfxStatOK;
  }

#ifdef NEIGHBOURS
  if (strcmp(action, kOfxImageEffectActionGetFramesNeeded) == 0) {
    double time = 0.0;
    if (!outArgs ||
        g_props->propGetDouble(inArgs, kOfxPropTime, 0, &time) != kOfxStatOK) {
      return kOfxStatFailed;
    }
    /* The neighbour and this frame. -DTIME_BLIND declares the same range and
     * then fetches t twice, because the range is what the plug-in says and the
     * picture is where that answer is checked. */
    double range[2] = {time - 1.0, time};
    g_props->propSetDoubleN(outArgs, "OfxImageClipPropFrameRange_Source", 2, range);
    return kOfxStatOK;
  }
#endif

  if (strcmp(action, kOfxImageEffectActionRender) == 0) {
    return render((void*)handle, inArgs);
  }

  return kOfxStatOK;
}

static OfxPlugin plugin = {
  kOfxImageEffectPluginApi, 1, PLUGIN_ID, 1, 0, setHost, mainEntry
};

#if defined(TWO_FACTORIES)
/* A second registered plug-in in the same module, with its own identifier. The
 * export table is still the same two entry points, so a check that counts
 * exports cannot tell this module from a one-plug-in one: only a host that walks
 * the indexes and reads pluginIdentifier sees the difference. The harness asks by
 * index (--plugin-index) and names what the module registers. */
static OfxPlugin second = {
  kOfxImageEffectPluginApi, 1, "com.testkit.control.second", 1, 0, setHost, mainEntry
};

int OfxGetNumberOfPlugins(void) { return 2; }

OfxPlugin* OfxGetPlugin(int nth)
{
  if (nth == 0) return &plugin;
  if (nth == 1) return &second;
  return 0;
}
#else
int OfxGetNumberOfPlugins(void) { return 1; }

OfxPlugin* OfxGetPlugin(int nth)
{
  return nth == 0 ? &plugin : 0;
}
#endif
