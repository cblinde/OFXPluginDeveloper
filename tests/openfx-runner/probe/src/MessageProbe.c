/* SPDX-License-Identifier: BSD-3-Clause
 *
 * The message probe: the plug-in the third-party host loads for backlog rows
 * 139 and 141.
 *
 * Row 141 exists because every message suite call this repository answers
 * itself is answered kOfxStatOK - `testkit/fake_host.cpp`'s messageFn,
 * persistentMessageFn and clearPersistentMessageFn always say yes - so the
 * branch a plug-in takes when a host refuses is never run. Nothing in
 * `templates/` calls the message suite at all, so no bundle here could pose the
 * question. This probe does: during a render it posts one log message and
 * writes down the status the host returned, then renders normally whatever that
 * status was. `openfx-runner` answers from a queue configured per instance
 * (`ConfigureMessageSuiteResponses`), so the test can ask for OK and for Failed
 * in two runs and require the probe's log to name each - a case that passes only
 * when the host answered what was configured.
 *
 * Row 139 needs one more thing a template cannot give: the time the host passed
 * to a render. The templates declare `setTemporalClipAccess(false)` and ignore
 * `kOfxPropTime`, so a sequence through the host proves the frames by their
 * file names and their pixels and says nothing about the time value. The probe
 * writes it into its log, one line per render.
 *
 * The render itself is the reference template's arithmetic - RGB times `gain`,
 * alpha copied - so the probe's frames are compared with the same golden as the
 * bundle under test. No tiling, no device, no spatial parameter: the subject of
 * both rows is the host's behaviour, and nothing in the probe should be able to
 * make a frame differ.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ofxCore.h"
#include "ofxGPURender.h" /* kOfxImageEffectPropCPURenderSupported */
#include "ofxImageEffect.h"
#include "ofxMessage.h"
#include "ofxParam.h"
#include "ofxProperty.h"

#define PROBE_ID "com.ofxplugindeveloper.messageprobe"
#define PROBE_LOG_ENV "MCOFX_PROBE_LOG"
#define PROBE_MESSAGE_ENV "MCOFX_PROBE_MESSAGE"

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

/* Append one line to $MCOFX_PROBE_LOG. Unset, which is every run but this test,
 * nothing is written and no file is created. One FILE* per line, because the
 * host may call render from more than one thread. */
static void logLine(const char* line)
{
  const char* target = getenv(PROBE_LOG_ENV);
  FILE* log = 0;
  if (!target || !*target) return;
  log = fopen(target, "a");
  if (!log) return;
  fputs(line, log);
  fputc('\n', log);
  fclose(log);
}

static const char* statusName(OfxStatus status)
{
  if (status == kOfxStatOK) return "ok";
  if (status == kOfxStatFailed) return "failed";
  if (status == kOfxStatReplyDefault) return "default";
  if (status == kOfxStatErrUnsupported) return "unsupported";
  return "other";
}

static OfxStatus render(void* handle, OfxPropertySetHandle inArgs)
{
  char line[256];
  OfxParamSetHandle paramSet = 0;
  double time = 0.0;
  int window[4] = {0, 0, 0, 0};
  double gain = 1.0;
  OfxParamHandle gainParam = 0;
  OfxStatus status = kOfxStatErrMissingHostFeature;
  const OfxMessageSuiteV1* message = 0;
  OfxImageClipHandle srcClip = 0;
  OfxImageClipHandle dstClip = 0;
  OfxPropertySetHandle srcProps = 0;
  OfxPropertySetHandle dstProps = 0;
  void* srcData = 0;
  void* dstData = 0;
  int srcRowBytes = 0;
  int dstRowBytes = 0;
  int sb[4] = {0, 0, 0, 0};
  int db[4] = {0, 0, 0, 0};
  int x = 0;
  int y = 0;
  float scale = 1.0f;

  g_props->propGetDouble(inArgs, kOfxPropTime, 0, &time);
  g_props->propGetIntN(inArgs, kOfxImageEffectPropRenderWindow, 4, window);

  /* The question this probe exists for: ask the host something it is allowed to
   * refuse, and keep rendering either way. The status is the evidence, so it is
   * written down before anything can fail. Only when the run asked for it: a
   * frame produced for another row should not carry a message nobody configured
   * a response for. */
  if (getenv(PROBE_MESSAGE_ENV) && *getenv(PROBE_MESSAGE_ENV)) {
    if (g_host) {
      message = (const OfxMessageSuiteV1*)g_host->fetchSuite(g_host->host, kOfxMessageSuite, 1);
    }
    if (message && message->message) {
      status = message->message(handle, kOfxMessageLog, "message-probe",
                                "openfx-runner message probe: the host may refuse this");
    }
    snprintf(line, sizeof line, "render time=%.3f window=%d,%d,%d,%d message=%s status=%d", time,
             window[0], window[1], window[2], window[3], statusName(status), (int)status);
  } else {
    snprintf(line, sizeof line, "render time=%.3f window=%d,%d,%d,%d", time, window[0], window[1],
             window[2], window[3]);
  }
  logLine(line);

  /* Every suite is asked for its own handle rather than cast from the effect's:
   * openfx-runner keeps a registry per handle type, so an effect handle handed
   * to the parameter suite panics the host with "Bad handle". A host that keeps
   * one registry would not care; a plug-in that casts is relying on that, and
   * nothing in the OFX headers promises it. */
  if (g_effects->getParamSet((OfxImageEffectHandle)handle, &paramSet) != kOfxStatOK || !paramSet) {
    return kOfxStatFailed;
  }
  if (g_params->paramGetHandle(paramSet, "gain", &gainParam, 0) != kOfxStatOK || !gainParam) {
    return kOfxStatFailed;
  }
  if (g_params->paramGetValueAtTime(gainParam, time, &gain) != kOfxStatOK) return kOfxStatFailed;
  scale = (float)gain;

  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle, kOfxImageEffectSimpleSourceClipName,
                               &srcClip, 0) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetHandle((OfxImageEffectHandle)handle, kOfxImageEffectOutputClipName, &dstClip,
                               0) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetImage(srcClip, time, 0, &srcProps) != kOfxStatOK) {
    return kOfxStatFailed;
  }
  if (g_effects->clipGetImage(dstClip, time, 0, &dstProps) != kOfxStatOK) {
    g_effects->clipReleaseImage(srcProps);
    return kOfxStatFailed;
  }

  g_props->propGetPointer(srcProps, kOfxImagePropData, 0, &srcData);
  g_props->propGetInt(srcProps, kOfxImagePropRowBytes, 0, &srcRowBytes);
  g_props->propGetIntN(srcProps, kOfxImagePropBounds, 4, sb);
  g_props->propGetPointer(dstProps, kOfxImagePropData, 0, &dstData);
  g_props->propGetInt(dstProps, kOfxImagePropRowBytes, 0, &dstRowBytes);
  g_props->propGetIntN(dstProps, kOfxImagePropBounds, 4, db);

  /* The addresses and strides the host handed over, per render: a frame that
   * names the wrong pixels is a question about these numbers, and a log that
   * omits them cannot answer it. */
  snprintf(line, sizeof line,
           "bounds srcb=%d,%d,%d,%d srcrb=%d dstb=%d,%d,%d,%d dstrb=%d", sb[0], sb[1], sb[2],
           sb[3], srcRowBytes, db[0], db[1], db[2], db[3], dstRowBytes);
  logLine(line);

  /* Addressed from the published bounds, the way the SDK documents: the data
   * pointer is the first pixel of the bounds, not of the frame. */
  for (y = window[1]; y < window[3]; ++y) {
    const float* in = (const float*)((const char*)srcData +
                                     (long long)(y - sb[1]) * srcRowBytes +
                                     (long long)(window[0] - sb[0]) * 16);
    float* out = (float*)((char*)dstData + (long long)(y - db[1]) * dstRowBytes +
                          (long long)(window[0] - db[0]) * 16);
    for (x = window[0]; x < window[2]; ++x, in += 4, out += 4) {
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
    OfxPropertySetHandle props = 0;
    if (g_effects->getPropertySet((OfxImageEffectHandle)handle, &props) != kOfxStatOK || !props) {
      return kOfxStatFailed;
    }
    g_props->propSetString(props, kOfxPropLabel, 0, "Message Probe");
    g_props->propSetString(props, kOfxImageEffectPropSupportedContexts, 0,
                           kOfxImageEffectContextFilter);
    /* openfx-runner refuses an instance whose descriptor does not name float at
     * index 0, before describeInContext runs. */
    g_props->propSetString(props, kOfxImageEffectPropSupportedPixelDepths, 0, kOfxBitDepthFloat);
    g_props->propSetString(props, kOfxImageEffectPluginRenderThreadSafety, 0,
                           kOfxImageEffectRenderInstanceSafe);
    g_props->propSetString(props, kOfxImageEffectPropCPURenderSupported, 0, "true");
    g_props->propSetString(props, kOfxImageEffectPropNoSpatialAwareness, 0, "true");
    return kOfxStatOK;
  }

  if (strcmp(action, kOfxImageEffectActionDescribeInContext) == 0) {
    OfxPropertySetHandle srcProps = 0;
    OfxPropertySetHandle dstProps = 0;
    OfxPropertySetHandle gain = 0;
    OfxParamSetHandle paramSet = 0;
    if (g_effects->getParamSet((OfxImageEffectHandle)handle, &paramSet) != kOfxStatOK || !paramSet) {
      return kOfxStatFailed;
    }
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
    if (g_params->paramDefine(paramSet, kOfxParamTypeDouble, "gain", &gain) == kOfxStatOK && gain) {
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
  kOfxImageEffectPluginApi, 1, PROBE_ID, 1, 0, setHost, mainEntry
};

int OfxGetNumberOfPlugins(void) { return 1; }

OfxPlugin* OfxGetPlugin(int nth)
{
  return nth == 0 ? &plugin : 0;
}
