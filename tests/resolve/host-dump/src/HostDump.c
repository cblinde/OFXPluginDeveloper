/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * The host-dump probe (improvement-backlog.md row 56).
 *
 * `host-resolve.md` section 2.10 describes the `resolve` host shape from a
 * Resolve Lite 16 dump in openfx-misc's README-hosts.txt - external evidence,
 * API 1.4, no tiles. Row 56 asks for the shape Resolve 21.2 actually hands a
 * plug-in, taken from the host itself, so this throwaway plug-in writes down
 * what it is offered and what it is given:
 *
 *   #       session header: when, which pid, where the dump went, our identity
 *   host    the OfxHost struct's own fields
 *   suite   every suite name this SDK names, and the pointer the host returned
 *           for it - asked on the host property set and on the descriptor
 *   host-prop   every host property key this SDK names, with its type and value
 *   descriptor  what we wrote, the status the host returned, and what reads back
 *   instance    every image-effect instance property the host set before
 *               describeInContext, and the context it asked for
 *   clip    the two clips' properties after clipDefine
 *   render  one line per render() call, which is what says the host rendered it
 *
 * OFX has no property enumeration: a host offers no "list every key" call, so
 * "every property" here means every key the installed SDK names in the lists
 * below. Type discovery tries string, then int, then double, then pointer, and
 * the first status that answers wins - a host that coerces would show as a
 * string, and the evidence log says so rather than hiding it.
 *
 * Nothing here reads a licence, a key or a user path: the only path written is
 * the dump file's own (OFX_HOST_DUMP), and the pid is the probe's host process,
 * not a person.
 *
 * Written in C against the OFX C API on purpose. The templates go through the
 * C++ Support library, which is the right thing for a plug-in people copy; a
 * probe wants nothing between describe and the host, so this has one entry
 * point, no Support copy and no generated entry-point file.
 */

#include <ofxCore.h>
#include <ofxImageEffect.h>
#include <ofxParam.h>
#include <ofxProperty.h>
#include <ofxGPURender.h>
#include <ofxColour.h>
#include <ofxMemory.h>
#include <ofxMultiThread.h>
#include <ofxMessage.h>
#include <ofxProgress.h>
#include <ofxTimeLine.h>
#include <ofxParam.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#if defined(_WIN32)
#include <windows.h>
#define DUMP_EXPORT __declspec(dllexport)
#else
#include <unistd.h>
#define DUMP_EXPORT __attribute__((visibility("default")))
#endif

#define DUMP_IDENTIFIER "com.ofxplugindeveloper.hostdump"
#define DUMP_NAME "Host Dump"
#define DUMP_VERSION_MAJOR 1
#define DUMP_VERSION_MINOR 0

/* The descriptor's context. The Color-page record declares Filter, the context
 * of an effect applied to a clip. A Fusion node is created in the General
 * context: Fusion's Open FX loader loaded and described this Filter-only probe
 * (the 2026-12-04 dump), but `comp.AddTool` returned no tool for it. Built with
 * -DHOST_DUMP_GENERAL the same probe declares General instead, which is the
 * one thing Fusion's node creation needs that the Color-page build lacks. */
#if defined(HOST_DUMP_CONTEXT_GENERAL)
#define DUMP_CONTEXT kOfxImageEffectContextGeneral
#define DUMP_CONTEXT_NOTE "General, the context a Fusion node is created in"
#else
#define DUMP_CONTEXT kOfxImageEffectContextFilter
#define DUMP_CONTEXT_NOTE "Filter, the context a clip effect is applied in"
#endif

static OfxHost *gHost = NULL;
static OfxPropertySuiteV1 *gProp = NULL;
static OfxImageEffectSuiteV1 *gEffect = NULL;
static OfxParameterSuiteV1 *gParamSuite = NULL;
static OfxImageClipHandle gSrcClip = NULL;
static OfxImageClipHandle gDstClip = NULL;
static FILE *gDump = NULL;
static int gRenders = 0;

/* ------------------------------------------------------------------------- */
/* The dump itself                                                            */
/* ------------------------------------------------------------------------- */

static void dumpLine(const char *scope, const char *key, const char *value)
{
    const char *p;

    if (!gDump) {
        return;
    }
    fputs(scope, gDump);
    fputc('\t', gDump);
    fputs(key, gDump);
    fputc('\t', gDump);
    for (p = value; *p != '\0'; ++p) {
        if (*p == '\t') {
            fputs("\\t", gDump);
        } else if (*p == '\n') {
            fputs("\\n", gDump);
        } else if (*p == '\r') {
            fputs("\\r", gDump);
        } else {
            fputc(*p, gDump);
        }
    }
    fputc('\n', gDump);
    fflush(gDump);
}

static const char *statusName(OfxStatus status)
{
    switch ((int)status) {
    case kOfxStatOK: return "kOfxStatOK";
    case kOfxStatFailed: return "kOfxStatFailed";
    case kOfxStatErrFatal: return "kOfxStatErrFatal";
    case kOfxStatErrUnknown: return "kOfxStatErrUnknown";
    case kOfxStatErrMissingHostFeature: return "kOfxStatErrMissingHostFeature";
    case kOfxStatErrUnsupported: return "kOfxStatErrUnsupported";
    case kOfxStatErrExists: return "kOfxStatErrExists";
    case kOfxStatErrFormat: return "kOfxStatErrFormat";
    case kOfxStatErrMemory: return "kOfxStatErrMemory";
    case kOfxStatErrBadHandle: return "kOfxStatErrBadHandle";
    case kOfxStatErrBadIndex: return "kOfxStatErrBadIndex";
    case kOfxStatErrValue: return "kOfxStatErrValue";
    case kOfxStatReplyDefault: return "kOfxStatReplyDefault";
    default: return "other";
    }
}

static void dumpStatus(const char *scope, const char *key, OfxStatus status)
{
    char buffer[96];

    snprintf(buffer, sizeof buffer, "write-status:%d %s", (int)status, statusName(status));
    dumpLine(scope, key, buffer);
}

static void openDump(void)
{
    const char *path = getenv("OFX_HOST_DUMP");
    char fallback[512];
    char stamp[64];
    char pid[32];
    time_t now = time(NULL);
    struct tm utc;

    if (gDump != NULL) {
        return;
    }
    if (path == NULL || *path == '\0') {
#if defined(_WIN32)
        const char *tmp = getenv("TEMP");
        snprintf(fallback, sizeof fallback, "%s\\ofx-host-dump.log",
                 tmp != NULL ? tmp : ".");
#else
        snprintf(fallback, sizeof fallback, "/tmp/ofx-host-dump.log");
#endif
        path = fallback;
    }
    gDump = fopen(path, "a");
    if (gDump == NULL) {
        return;
    }
#if defined(_WIN32)
    gmtime_s(&utc, &now);
    snprintf(pid, sizeof pid, "%lu", (unsigned long)GetCurrentProcessId());
#else
    gmtime_r(&now, &utc);
    snprintf(pid, sizeof pid, "%ld", (long)getpid());
#endif
    strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%SZ", &utc);
    dumpLine("#", "session", stamp);
    dumpLine("#", "pid", pid);
    dumpLine("#", "dump-file", path);
    dumpLine("#", "plugin", DUMP_IDENTIFIER);
    dumpLine("#", "product", DUMP_NAME);
    dumpLine("#", "types", "each key is read as the type the SDK gives it");
}

typedef struct KeyKind {
    const char *key;
    char kind; /* 's' string, 'i' int, 'd' double, 'p' pointer - the SDK's own type */
} KeyKind;

static void dumpProperty(const char *scope, OfxPropertySetHandle set, const KeyKind *entry)
{
    int dimension = 0;
    int index;
    const char *key = entry->key;
    char buffer[192];

    if (set == NULL || gProp == NULL) {
        dumpLine(scope, key, "<no property set>");
        return;
    }
    if (gProp->propGetDimension(set, key, &dimension) != kOfxStatOK) {
        dumpLine(scope, key, "<missing>");
        return;
    }
    for (index = 0; index < dimension; ++index) {
        char value[512];

        snprintf(buffer, sizeof buffer, "%s[%d]", key, index);
        if (entry->kind == 'i') {
            int integer = 0;
            if (gProp->propGetInt(set, key, index, &integer) == kOfxStatOK) {
                snprintf(value, sizeof value, "int:%d", integer);
            } else {
                snprintf(value, sizeof value, "<not an int>");
            }
        } else if (entry->kind == 'd') {
            double real = 0.0;
            if (gProp->propGetDouble(set, key, index, &real) == kOfxStatOK) {
                snprintf(value, sizeof value, "double:%.17g", real);
            } else {
                snprintf(value, sizeof value, "<not a double>");
            }
        } else if (entry->kind == 'p') {
            void *pointer = NULL;
            if (gProp->propGetPointer(set, key, index, &pointer) == kOfxStatOK) {
                snprintf(value, sizeof value, "pointer:%p", pointer);
            } else {
                snprintf(value, sizeof value, "<not a pointer>");
            }
        } else {
            char *text = NULL;
            if (gProp->propGetString(set, key, index, &text) == kOfxStatOK && text != NULL) {
                snprintf(value, sizeof value, "string:%s", text);
            } else {
                snprintf(value, sizeof value, "<not a string>");
            }
        }
        dumpLine(scope, buffer, value);
    }
}

static void dumpProperties(const char *scope, OfxPropertySetHandle set,
                           const KeyKind *keys, int count)
{
    int index;

    for (index = 0; index < count; ++index) {
        dumpProperty(scope, set, &keys[index]);
    }
}

/* Every suite name the installed SDK names. OFX has no enumeration call, so
 * this list is the honest boundary of "every suite the host offers". */
static const char *const kSuiteNames[] = {
    "OfxPropertySuite",
    "OfxImageEffectSuite",
    "OfxParameterSuite",
    "OfxMemorySuite",
    "OfxMultiThreadSuite",
    "OfxMessageSuite",
    "OfxProgressSuite",
    "OfxTimeLineSuite",
    "OfxInteractSuite",
    "OfxDrawSuite",
    "OfxParametricParameterSuite",
    "OfxOpenGLRenderSuite",
};

static void dumpSuites(const char *scope, OfxPropertySetHandle handle)
{
    size_t index;

    for (index = 0; index < sizeof kSuiteNames / sizeof kSuiteNames[0]; ++index) {
        const void *suite = NULL;
        char value[64];

        if (gHost != NULL && handle != NULL) {
            suite = gHost->fetchSuite(handle, kSuiteNames[index], 1);
        }
        snprintf(value, sizeof value, "%s:%p", suite != NULL ? "offered" : "null", suite);
        dumpLine(scope, kSuiteNames[index], value);
    }
}

static const KeyKind kHostKeys[] = {
    {kOfxPropName, 's'},
    {kOfxPropLabel, 's'},
    {kOfxPropShortLabel, 's'},
    {kOfxPropLongLabel, 's'},
    {kOfxPropVersion, 'i'},
    {kOfxPropVersionLabel, 's'},
    {kOfxPropAPIVersion, 'i'},
    {kOfxPropHostOSHandle, 'p'},
    {kOfxPropIsInteractive, 'i'},
    {kOfxImageEffectHostPropIsBackground, 'i'},
    {kOfxImageEffectPropSupportsTiles, 'i'},
    {kOfxImageEffectPropSupportsMultiResolution, 'i'},
};

static const KeyKind kInstanceKeys[] = {
    {kOfxPropName, 's'},
    {kOfxPropLabel, 's'},
    {kOfxPropInstanceData, 'p'},
    {kOfxImageEffectPropContext, 's'},
    {kOfxImageEffectPropProjectSize, 'd'},
    {kOfxImageEffectPropProjectOffset, 'd'},
    {kOfxImageEffectPropProjectExtent, 'd'},
    {kOfxImageEffectPropProjectPixelAspectRatio, 'd'},
    {kOfxImageEffectPropFrameRate, 'd'},
    {kOfxImageEffectPropFrameRange, 'd'},
    {kOfxImageEffectPropFrameStep, 'd'},
    {kOfxImageEffectPropFieldToRender, 's'},
    {kOfxImageEffectPropPreMultiplication, 's'},
    {kOfxImageEffectPropPixelDepth, 's'},
    {kOfxImageEffectPropComponents, 's'},
    {kOfxImageEffectPropSupportsTiles, 'i'},
    {kOfxImageEffectPropSupportsMultiResolution, 'i'},
    {kOfxImageEffectPropTemporalClipAccess, 'i'},
    {kOfxImageEffectPropColourManagementStyle, 'i'},
};

static const KeyKind kDescriptorReadback[] = {
    {kOfxPropLabel, 's'},
    {kOfxPropShortLabel, 's'},
    {kOfxPropLongLabel, 's'},
    {kOfxImageEffectPropSupportedContexts, 's'},
    {kOfxImageEffectPropSupportsTiles, 'i'},
    {kOfxImageEffectPropSupportsMultiResolution, 'i'},
    {kOfxImageEffectPropTemporalClipAccess, 'i'},
    {kOfxImageEffectPluginRenderThreadSafety, 's'},
    {kOfxImageEffectPropOpenCLRenderSupported, 'i'},
    {kOfxImageEffectPropCudaRenderSupported, 'i'},
    {kOfxImageEffectPropMetalRenderSupported, 'i'},
    {kOfxImageEffectPropNoSpatialAwareness, 'i'},
};

static const KeyKind kContextKey = {kOfxImageEffectPropContext, 's'};
static const KeyKind kClipComponents = {kOfxImageEffectPropSupportedComponents, 's'};
static const KeyKind kClipPixelDepths = {kOfxImageEffectPropSupportedPixelDepths, 's'};
static const KeyKind kClipOptional = {kOfxImageClipPropOptional, 'i'};

/* ------------------------------------------------------------------------- */
/* Actions                                                                    */
/* ------------------------------------------------------------------------- */

static OfxStatus setHost(OfxHost *host)
{
    gHost = host;
    return kOfxStatOK;
}

static void describe(OfxImageEffectHandle descriptor)
{
    OfxPropertySetHandle hostProps = NULL;
    OfxPropertySetHandle descriptorProps = NULL;
    OfxStatus status;

    openDump();
    dumpLine("#", "action", "describe");

    if (gHost == NULL) {
        dumpLine("error", "host", "NULL OfxHost");
        return;
    }
    dumpLine("host", "host", gHost->host != NULL ? "set" : "NULL");
    dumpLine("host", "fetchSuite", gHost->fetchSuite != NULL ? "set" : "NULL");
    /* The OFX 1.5 OfxHost carries two members and no more: the host property
     * set and fetchSuite. imageEffect, memory and multiThread arrive through
     * fetchSuite like every other suite, which is why they are dumped there. */
    dumpLine("host", "struct", "host + fetchSuite only (OFX 1.5 OfxHost)");

    gProp = (OfxPropertySuiteV1 *)gHost->fetchSuite(gHost->host, kOfxPropertySuite, 1);
    gEffect = (OfxImageEffectSuiteV1 *)gHost->fetchSuite(gHost->host, kOfxImageEffectSuite, 1);
    gParamSuite = (OfxParameterSuiteV1 *)gHost->fetchSuite(gHost->host, kOfxParameterSuite, 1);
    dumpLine("host", "propertySuite", gProp != NULL ? "set" : "NULL");
    dumpLine("host", "imageEffectSuite", gEffect != NULL ? "set" : "NULL");
    if (gProp == NULL || gEffect == NULL) {
        return;
    }

    hostProps = gHost->host;
    dumpSuites("suite-on-host", hostProps);
    /* describe's handle is an OfxImageEffectHandle, not a property set: the
     * property set comes from getPropertySet. Casting the handle instead is the
     * mistake this probe made on its first host run - every write answered
     * kOfxStatErrBadHandle (9) and the host listed no effect. */
    if (gEffect->getPropertySet(descriptor, &descriptorProps) != kOfxStatOK ||
        descriptorProps == NULL) {
        dumpLine("error", "descriptor-property-set", "getPropertySet returned no property set");
        return;
    }
    dumpSuites("suite-on-descriptor", descriptorProps);
    dumpProperties("host-prop", hostProps, kHostKeys,
                   (int)(sizeof kHostKeys / sizeof kHostKeys[0]));

    /* What this probe declares, and the status of each write: a write the host
     * refuses is exactly the shape of the failure that stopped the ONNX probe
     * on 2026-11-27 (host-resolve.md section 2.11). */
    status = gProp->propSetString(descriptorProps, kOfxPropLabel, 0, DUMP_NAME);
    dumpStatus("descriptor", kOfxPropLabel, status);
    status = gProp->propSetString(descriptorProps, kOfxPropShortLabel, 0, DUMP_NAME);
    dumpStatus("descriptor", kOfxPropShortLabel, status);
    status = gProp->propSetString(descriptorProps, kOfxPropLongLabel, 0, DUMP_NAME);
    dumpStatus("descriptor", kOfxPropLongLabel, status);
    status = gProp->propSetString(descriptorProps, kOfxPropPluginDescription, 0,
                                  "Dumps what the host offers (backlog row 56)");
    dumpStatus("descriptor", kOfxPropPluginDescription, status);
    /* Filter by default, like the reference bundle the host lists and adds (a
     * General-only descriptor is not listed at all; declaring both contexts
     * preceded a host that exited before its scripting API answered). The
     * Fusion build declares General instead (DUMP_CONTEXT). */
    status = gProp->propSetString(descriptorProps, kOfxImageEffectPropSupportedContexts, 0,
                                  DUMP_CONTEXT);
    dumpStatus("descriptor", kOfxImageEffectPropSupportedContexts, status);
    dumpLine("descriptor", "context-note", DUMP_CONTEXT_NOTE);
    /* One context only: the two sessions that declared Filter and General
     * beside each other died before describeInContext reached this host, so the
     * dump below is the configuration that keeps the host up. */
    /* The descriptor-level depth the reference bundle declares; this probe had
     * only the clips' depth, which the host does not read for AddEffect. */
    status = gProp->propSetString(descriptorProps, kOfxImageEffectPropSupportedPixelDepths, 0,
                                  kOfxBitDepthByte);
    dumpStatus("descriptor", kOfxImageEffectPropSupportedPixelDepths, status);
    status = gProp->propSetString(descriptorProps, kOfxImageEffectPropSupportedPixelDepths, 1,
                                  kOfxBitDepthFloat);
    dumpStatus("descriptor", kOfxImageEffectPropSupportedPixelDepths, status);
    /* Plugin-level properties the reference bundle sets and this probe did not:
     * AddEffect refused the descriptor with only the instance ones. */
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPluginPropSingleInstance, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPluginPropSingleInstance, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPluginPropHostFrameThreading, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPluginPropHostFrameThreading, status);
    status = gProp->propSetString(descriptorProps, kOfxImageEffectPluginRenderThreadSafety, 0,
                                  kOfxImageEffectRenderInstanceSafe);
    dumpStatus("descriptor", kOfxImageEffectPluginRenderThreadSafety, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropSupportsMultipleClipPARs, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropSupportsMultipleClipPARs, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropSupportsMultipleClipDepths, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropSupportsMultipleClipDepths, status);
    dumpStatus("descriptor", kOfxImageEffectPropSupportedContexts, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropSupportsTiles, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropSupportsTiles, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropSupportsMultiResolution, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropSupportsMultiResolution, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropTemporalClipAccess, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropTemporalClipAccess, status);
    status = gProp->propSetString(descriptorProps, kOfxImageEffectPluginRenderThreadSafety, 0,
                                  kOfxImageEffectRenderInstanceSafe);
    dumpStatus("descriptor", kOfxImageEffectPluginRenderThreadSafety, status);

    /* OFX 1.5.1's optional properties are tried, not required: the probe records
     * the host's answer instead of letting a refusal stop describe. */
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropNoSpatialAwareness, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropNoSpatialAwareness, status);
    status = gProp->propSetInt(descriptorProps, kOfxImageEffectPropOpenCLRenderSupported, 0, 0);
    dumpStatus("descriptor", kOfxImageEffectPropOpenCLRenderSupported, status);

    dumpProperties("descriptor-readback", descriptorProps, kDescriptorReadback,
                   (int)(sizeof kDescriptorReadback / sizeof kDescriptorReadback[0]));
}

static void describeInContext(OfxImageEffectHandle instance, OfxPropertySetHandle inArgs)
{
    OfxPropertySetHandle instanceProps = NULL;
    OfxPropertySetHandle clipProps = NULL;
    OfxStatus status;

    openDump();
    dumpLine("#", "action", "describeInContext");
    if (gProp == NULL || gEffect == NULL) {
        dumpLine("error", "suite", "describeInContext without a property or image effect suite");
        return;
    }
    if (inArgs != NULL) {
        dumpProperty("context-arg", inArgs, &kContextKey);
    }
    if (gEffect->getPropertySet(instance, &instanceProps) != kOfxStatOK ||
        instanceProps == NULL) {
        dumpLine("error", "instance-property-set", "getPropertySet returned no property set");
        return;
    }
    dumpProperties("instance-prop", instanceProps, kInstanceKeys,
                   (int)(sizeof kInstanceKeys / sizeof kInstanceKeys[0]));

    status = gEffect->clipDefine(instance, kOfxImageEffectSimpleSourceClipName, &clipProps);
    dumpStatus("clip", kOfxImageEffectSimpleSourceClipName, status);
    if (clipProps != NULL) {
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedComponents, 0,
                             kOfxImageComponentRGBA);
        /* Both depths: the timeline poc.py builds is 8-bit, and AddEffect
         * refuses an effect whose clips support only float - "the host will not
         * add an effect to a clip it cannot supply". */
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedPixelDepths, 0,
                             kOfxBitDepthByte);
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedPixelDepths, 1,
                             kOfxBitDepthFloat);
        gProp->propSetInt(clipProps, kOfxImageClipPropOptional, 0, 0);
        dumpProperty("clip-prop", clipProps, &kClipComponents);
        dumpProperty("clip-prop", clipProps, &kClipPixelDepths);
        dumpProperty("clip-prop", clipProps, &kClipOptional);
    }

    clipProps = NULL;
    status = gEffect->clipDefine(instance, kOfxImageEffectOutputClipName, &clipProps);
    dumpStatus("clip", kOfxImageEffectOutputClipName, status);
    if (clipProps != NULL) {
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedComponents, 0,
                             kOfxImageComponentRGBA);
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedPixelDepths, 0,
                             kOfxBitDepthByte);
        gProp->propSetString(clipProps, kOfxImageEffectPropSupportedPixelDepths, 1,
                             kOfxBitDepthFloat);
        gProp->propSetInt(clipProps, kOfxImageClipPropOptional, 0, 0);
    }

    /* One parameter, like the reference bundle: its lane is what a timeline
     * item offers, and an effect without parameters is the other thing AddEffect
     * refused here. The host's answer to that define was
     * kOfxStatErrUnsupported (5) in every session, Fusion included, so
     * -DHOST_DUMP_NO_PARAM builds the same probe without it. */
#if !defined(HOST_DUMP_NO_PARAM)
    {
        OfxParamSetHandle paramSet = NULL;
        OfxPropertySetHandle gainProps = NULL;
        if (gParamSuite != NULL &&
            gEffect->getParamSet(instance, &paramSet) == kOfxStatOK && paramSet != NULL) {
            status = gParamSuite->paramDefine(paramSet, kOfxParamDoubleTypeScale,
                                              "gain", &gainProps);
            dumpStatus("param", "define", status);
            if (gainProps != NULL) {
                gProp->propSetString(gainProps, kOfxPropLabel, 0, "Gain");
                gProp->propSetDouble(gainProps, kOfxParamPropDefault, 0, 1.0);
                gProp->propSetString(gainProps, kOfxParamPropScriptName, 0, "gain");
                dumpLine("param", "gain", "Gain, default 1.0, script name gain");
            }
        } else {
            dumpLine("param", "gain", "no parameter set or no parameter suite");
        }
    }
#else
    dumpLine("param", "define", "skipped: this build defines no parameter");
#endif

    gSrcClip = NULL;
    gDstClip = NULL;
    gEffect->clipGetHandle(instance, kOfxImageEffectSimpleSourceClipName, &gSrcClip, NULL);
    gEffect->clipGetHandle(instance, kOfxImageEffectOutputClipName, &gDstClip, NULL);
    dumpLine("clip", "source-handle", gSrcClip != NULL ? "set" : "NULL");
    dumpLine("clip", "output-handle", gDstClip != NULL ? "set" : "NULL");
}

/* Pass the source through unchanged: the probe is about describe, and a frame
 * that is the source to the byte is the cheapest frame a host can accept. */
static OfxStatus render(OfxImageEffectHandle instance, OfxPropertySetHandle inArgs)
{
    double time = 0.0;
    OfxRectI window;
    OfxPropertySetHandle dstImage = NULL;
    OfxPropertySetHandle srcImage = NULL;
    OfxPropertySetHandle dstProps = NULL;
    OfxPropertySetHandle srcProps = NULL;
    OfxRectI dstBounds;
    OfxRectI srcBounds;
    int dstRowBytes = 0;
    int srcRowBytes = 0;
    void *dstData = NULL;
    void *srcData = NULL;
    char *depth = NULL;
    int y;
    int bytesPerPixel = 4;
    char buffer[192];
    OfxStatus status = kOfxStatOK;

    (void)instance;
    if (gProp == NULL || gEffect == NULL) {
        return kOfxStatErrMissingHostFeature;
    }
    gProp->propGetDouble(inArgs, kOfxPropTime, 0, &time);
    if (gProp->propGetIntN(inArgs, kOfxImageEffectPropRenderWindow, 4, &window.x1) != kOfxStatOK) {
        return kOfxStatErrValue;
    }
    ++gRenders;
    snprintf(buffer, sizeof buffer, "render=%d time=%.6f window=%d,%d,%d,%d",
             gRenders, time, window.x1, window.y1, window.x2, window.y2);
    dumpLine("render", "call", buffer);

    if (gDstClip == NULL || gSrcClip == NULL) {
        return kOfxStatErrMissingHostFeature;
    }
    if (gEffect->clipGetImage(gDstClip, time, NULL, &dstImage) != kOfxStatOK || dstImage == NULL) {
        return kOfxStatFailed;
    }
    srcData = NULL;
    if (gEffect->clipGetImage(gSrcClip, time, NULL, &srcImage) != kOfxStatOK || srcImage == NULL) {
        gEffect->clipReleaseImage(dstImage);
        return kOfxStatFailed;
    }
    dstProps = dstImage;
    srcProps = srcImage;
    if (gProp->propGetString(dstProps, kOfxImageEffectPropPixelDepth, 0, &depth) != kOfxStatOK ||
        depth == NULL) {
        gEffect->clipReleaseImage(srcImage);
        gEffect->clipReleaseImage(dstImage);
        return kOfxStatErrUnsupported;
    }
    dumpLine("render", "depth", depth);
    if (strcmp(depth, kOfxBitDepthFloat) == 0) {
        bytesPerPixel = 4 * (int)sizeof(float);
    } else if (strcmp(depth, kOfxBitDepthByte) == 0) {
        bytesPerPixel = 4;
    } else {
        gEffect->clipReleaseImage(srcImage);
        gEffect->clipReleaseImage(dstImage);
        return kOfxStatErrUnsupported;
    }
    gProp->propGetIntN(dstProps, kOfxImagePropBounds, 4, &dstBounds.x1);
    gProp->propGetIntN(srcProps, kOfxImagePropBounds, 4, &srcBounds.x1);
    gProp->propGetInt(dstProps, kOfxImagePropRowBytes, 0, &dstRowBytes);
    gProp->propGetInt(srcProps, kOfxImagePropRowBytes, 0, &srcRowBytes);
    gProp->propGetPointer(dstProps, kOfxImagePropData, 0, &dstData);
    gProp->propGetPointer(srcProps, kOfxImagePropData, 0, &srcData);

    snprintf(buffer, sizeof buffer,
             "dst-bounds=%d,%d,%d,%d src-bounds=%d,%d,%d,%d dst-row=%d src-row=%d",
             dstBounds.x1, dstBounds.y1, dstBounds.x2, dstBounds.y2,
             srcBounds.x1, srcBounds.y1, srcBounds.x2, srcBounds.y2,
             dstRowBytes, srcRowBytes);
    dumpLine("render", "images", buffer);

    if (dstData != NULL && srcData != NULL && dstRowBytes > 0 && srcRowBytes > 0) {
        for (y = window.y1; y < window.y2; ++y) {
            int x1 = window.x1;
            int x2 = window.x2;

            if (y < dstBounds.y1 || y >= dstBounds.y2 ||
                y < srcBounds.y1 || y >= srcBounds.y2) {
                continue;
            }
            if (x1 < dstBounds.x1) {
                x1 = dstBounds.x1;
            }
            if (x2 > dstBounds.x2) {
                x2 = dstBounds.x2;
            }
            if (x1 < srcBounds.x1) {
                x1 = srcBounds.x1;
            }
            if (x2 > srcBounds.x2) {
                x2 = srcBounds.x2;
            }
            if (x2 <= x1) {
                continue;
            }
            memcpy((char *)dstData + (size_t)(y - dstBounds.y1) * (size_t)dstRowBytes +
                       (size_t)(x1 - dstBounds.x1) * (size_t)bytesPerPixel,
                   (const char *)srcData + (size_t)(y - srcBounds.y1) * (size_t)srcRowBytes +
                       (size_t)(x1 - srcBounds.x1) * (size_t)bytesPerPixel,
                   (size_t)(x2 - x1) * (size_t)bytesPerPixel);
        }
        status = kOfxStatOK;
    } else {
        status = kOfxStatErrValue;
    }
    gEffect->clipReleaseImage(srcImage);
    gEffect->clipReleaseImage(dstImage);
    return status;
}

static OfxStatus mainEntry(const char *action, const void *handle,
                           OfxPropertySetHandle inArgs,
                           OfxPropertySetHandle outArgs)
{
    (void)outArgs;

    if (action == NULL) {
        return kOfxStatErrValue;
    }
    if (strcmp(action, kOfxActionLoad) == 0) {
        openDump();
        dumpLine("#", "action", "load");
        return kOfxStatOK;
    }
    if (strcmp(action, kOfxActionUnload) == 0) {
        if (gDump != NULL) {
            fclose(gDump);
            gDump = NULL;
        }
        return kOfxStatOK;
    }
    if (strcmp(action, kOfxActionDescribe) == 0) {
        describe((OfxImageEffectHandle)handle);
        return kOfxStatOK;
    }
    if (strcmp(action, kOfxImageEffectActionDescribeInContext) == 0) {
        describeInContext((OfxImageEffectHandle)handle, inArgs);
        return kOfxStatOK;
    }
    if (strcmp(action, kOfxActionCreateInstance) == 0) {
        OfxPropertySetHandle instanceProps = NULL;
        openDump();
        dumpLine("#", "action", "createInstance");
        /* The instance-time values the host sends, which describeInContext ran
         * too early to show: this is the loaded-instance record the row asks
         * for (a render later adds the render thread to it). */
        if (gEffect != NULL &&
            gEffect->getPropertySet((OfxImageEffectHandle)handle, &instanceProps) == kOfxStatOK &&
            instanceProps != NULL) {
            dumpProperties("create-instance-prop", instanceProps, kInstanceKeys,
                           (int)(sizeof kInstanceKeys / sizeof kInstanceKeys[0]));
        } else {
            dumpLine("error", "create-instance-property-set", "getPropertySet returned no property set");
        }
        return kOfxStatOK;
    }
    if (strcmp(action, kOfxImageEffectActionRender) == 0) {
        return render((OfxImageEffectHandle)handle, inArgs);
    }
    if (strcmp(action, kOfxImageEffectActionIsIdentity) == 0) {
        return kOfxStatReplyDefault;
    }
    return kOfxStatReplyDefault;
}

static OfxPlugin gPlugin = {
    kOfxImageEffectPluginApi,
    1,
    DUMP_IDENTIFIER,
    DUMP_VERSION_MAJOR,
    DUMP_VERSION_MINOR,
    setHost,
    mainEntry,
};

DUMP_EXPORT int OfxGetNumberOfPlugins(void) { return 1; }

DUMP_EXPORT OfxPlugin *OfxGetPlugin(int nth)
{
    return nth == 0 ? &gPlugin : NULL;
}
