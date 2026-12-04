/* SPDX-License-Identifier: BSD-3-Clause
 *
 * Shipped-library control: the module loads only if the library beside it does.
 *
 * The bundle stage copies a runtime the plug-in links (ONNX Runtime, cudart), and
 * a bundle that is present but whose shipped library cannot be loaded is the case
 * nothing tested: the loader refuses it before describe, and the harness has to
 * report that refusal by the name of the library instead of crashing or passing.
 *
 * The import is not a real library, on purpose: `ofx_testkit_helper` is built
 * into libhelper beside this module, linked through a NEEDED entry (Linux) or an
 * import table (Windows), and then the library file is replaced with a file that
 * is not a shared object. The module is then unloadable for the same reason a
 * bundle with a corrupt runtime is, and the loader's own message names it.
 *
 * Nothing here inspects a bundle directory: it is a module and the one library
 * beside it, which is what the loader sees either way. The bundle-shaped copy
 * stage (tools/stage-bundle.ps1) is untouched.
 */
#include <string.h>

#include "ofxCore.h"
#include "ofxGPURender.h"
#include "ofxImageEffect.h"
#include "ofxParam.h"
#include "ofxProperty.h"

#if defined(_WIN32)
__declspec(dllimport) int ofx_testkit_helper(void);
#else
extern int ofx_testkit_helper(void);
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

static OfxStatus render(void* handle, OfxPropertySetHandle inArgs)
{
  (void)inArgs;
  /* Never reached: the loader refuses the module before describe. The call keeps
   * the import in the image, which is the whole point of the control. */
  if (ofx_testkit_helper() != 42) return kOfxStatFailed;
  (void)handle;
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
    /* The intact-library pass is a whole contract run, so the descriptor carries
     * what the harness requires of any plug-in: the CPU capability, no spatial
     * awareness, and instance-safe rendering. The control's subject is the load,
     * not the descriptor. */
    g_props->propSetString(props, kOfxImageEffectPropCPURenderSupported, 0, "true");
    g_props->propSetString(props, kOfxImageEffectPropNoSpatialAwareness, 0, "true");
    g_props->propSetString(props, kOfxImageEffectPluginRenderThreadSafety, 0,
                           kOfxImageEffectRenderInstanceSafe);
    return kOfxStatOK;
  }

  if (strcmp(action, kOfxImageEffectActionDescribeInContext) == 0) {
    OfxPropertySetHandle srcProps = 0;
    OfxPropertySetHandle dstProps = 0;
    g_effects->clipDefine((OfxImageEffectHandle)handle, kOfxImageEffectSimpleSourceClipName,
                          &srcProps);
    g_props->propSetString(srcProps, kOfxImageEffectPropSupportedComponents, 0,
                           kOfxImageComponentRGBA);
    g_effects->clipDefine((OfxImageEffectHandle)handle, kOfxImageEffectOutputClipName, &dstProps);
    g_props->propSetString(dstProps, kOfxImageEffectPropSupportedComponents, 0,
                           kOfxImageComponentRGBA);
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
  kOfxImageEffectPluginApi, 1, "com.testkit.negative.baddeps", 1, 0, setHost, mainEntry
};

int OfxGetNumberOfPlugins(void) { return 1; }

OfxPlugin* OfxGetPlugin(int nth)
{
  return nth == 0 ? &plugin : 0;
}
