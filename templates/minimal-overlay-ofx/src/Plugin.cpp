// SPDX-License-Identifier: BSD-3-Clause
//
// The reference overlay plug-in: a pointwise crosshair drawn over the source.
//
//   enabled, thickness (1..16 pixels), intensity (0..1)
//
// The crosshair is centred in the source bounds. A pixel is on the crosshair
// when it lies in the vertical band at the centre column or the horizontal band
// at the centre row:
//
//   half = thickness / 2 (integer), cx = x1 + width / 2, cy = y1 + height / 2
//   on = (x >= cx - half && x < cx - half + thickness) ||
//        (y >= cy - half && y < cy - half + thickness)
//
// On a line pixel RGB blends from source to white by intensity; all other
// pixels copy the source, and alpha is unchanged. With enabled off (the
// default) or intensity 0 the plug-in is the identity.
//
// The test ladder (test/) compares a non-constant source against goldens for a
// thin crosshair and a thicker full-intensity crosshair, checks that the
// unchanged source golden fails when the overlay is enabled, and checks that a
// host refusing the CPU capability write still loads it.
#include <memory>

#include "ofxsImageEffect.h"
#include "ofxsProcessing.h"
#include "ofxGPURender.h"

namespace {

constexpr int kVersionMajor = 1;
constexpr int kVersionMinor = 0;

const char* const kPluginIdentifier = "com.ofxplugindeveloper.crosshair";
const char* const kPluginName = "Crosshair Overlay";
const char* const kParamEnabled = "enabled";
const char* const kParamThickness = "thickness";
const char* const kParamIntensity = "intensity";

constexpr int kComponents = 4;

void overlayPixel(float* dst, const float* src, bool onLine, float intensity)
{
    if (!onLine) {
        for (int c = 0; c < kComponents; ++c) {
            dst[c] = src[c];
        }
        return;
    }
    const float keep = 1.0f - intensity;
    for (int c = 0; c < 3; ++c) {
        dst[c] = src[c] * keep + intensity;
    }
    dst[3] = src[3];
}

class CrosshairOverlayProcessor : public OFX::ImageProcessor {
public:
    explicit CrosshairOverlayProcessor(OFX::ImageEffect& effect)
        : OFX::ImageProcessor(effect)
        , _src(nullptr)
        , _enabled(false)
        , _thickness(1)
        , _intensity(0.0f)
    {
    }

    void setSrc(OFX::Image* src) { _src = src; }
    void setOverlay(bool enabled, int thickness, double intensity)
    {
        _enabled = enabled;
        _thickness = thickness;
        _intensity = static_cast<float>(intensity);
    }

    void multiThreadProcessImages(OfxRectI window) override
    {
        const OfxRectI sb = _src->getBounds();
        if (sb.x2 <= sb.x1 || sb.y2 <= sb.y1) {
            return;
        }
        const int width = sb.x2 - sb.x1;
        const int height = sb.y2 - sb.y1;
        const int half = _thickness / 2;
        const int cx = sb.x1 + width / 2;
        const int cy = sb.y1 + height / 2;
        for (int y = window.y1; y < window.y2; ++y) {
            if (_effect.abort()) {
                break;
            }
            float* dstRow = static_cast<float*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            const bool horizontal = _enabled && y >= cy - half && y < cy - half + _thickness;
            for (int x = window.x1; x < window.x2; ++x, dstRow += kComponents) {
                const float* srcPixel =
                    static_cast<const float*>(_src->getPixelAddress(x, y));
                if (srcPixel == nullptr) {
                    for (int c = 0; c < kComponents; ++c) {
                        dstRow[c] = 0.0f;
                    }
                    continue;
                }
                const bool vertical = _enabled && x >= cx - half && x < cx - half + _thickness;
                overlayPixel(dstRow, srcPixel, horizontal || vertical, _intensity);
            }
        }
    }

private:
    OFX::Image* _src;
    bool _enabled;
    int _thickness;
    float _intensity;
};

class CrosshairOverlayPlugin : public OFX::ImageEffect {
public:
    explicit CrosshairOverlayPlugin(OfxImageEffectHandle handle)
        : OFX::ImageEffect(handle)
        , _dstClip(nullptr)
        , _srcClip(nullptr)
        , _enabled(nullptr)
        , _thickness(nullptr)
        , _intensity(nullptr)
    {
        _dstClip = fetchClip(kOfxImageEffectOutputClipName);
        _srcClip = fetchClip(kOfxImageEffectSimpleSourceClipName);
        _enabled = fetchBooleanParam(kParamEnabled);
        _thickness = fetchIntParam(kParamThickness);
        _intensity = fetchDoubleParam(kParamIntensity);
        if (_dstClip == nullptr || _srcClip == nullptr || _enabled == nullptr ||
            _thickness == nullptr || _intensity == nullptr) {
            OFX::throwSuiteStatusException(kOfxStatErrMissingHostFeature);
        }
    }

    void render(const OFX::RenderArguments& args) override
    {
        if (_dstClip->getPixelDepth() != OFX::eBitDepthFloat ||
            _dstClip->getPixelComponents() != OFX::ePixelComponentRGBA) {
            OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
        }

        std::unique_ptr<OFX::Image> dst(_dstClip->fetchImage(args.time));
        if (dst == nullptr) {
            if (abort()) {
                return;
            }
            OFX::throwSuiteStatusException(kOfxStatFailed);
        }

        std::unique_ptr<OFX::Image> src;
        if (_srcClip->isConnected()) {
            src.reset(_srcClip->fetchImage(args.time));
        }
        if (src == nullptr) {
            if (abort()) {
                return;
            }
            OFX::throwSuiteStatusException(kOfxStatFailed);
        }

        if (src->getPixelDepth() != dst->getPixelDepth() ||
            src->getPixelComponents() != dst->getPixelComponents()) {
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        }

        const OfxRectI& sb = src->getBounds();
        if (args.renderWindow.x1 < sb.x1 || args.renderWindow.y1 < sb.y1 ||
            args.renderWindow.x2 > sb.x2 || args.renderWindow.y2 > sb.y2) {
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        }
        const OfxRectI& db = dst->getBounds();
        if (args.renderWindow.x1 < db.x1 || args.renderWindow.y1 < db.y1 ||
            args.renderWindow.x2 > db.x2 || args.renderWindow.y2 > db.y2) {
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        }

        CrosshairOverlayProcessor processor(*this);
        processor.setDstImg(dst.get());
        processor.setSrc(src.get());
        processor.setOverlay(_enabled->getValueAtTime(args.time),
                             static_cast<int>(_thickness->getValueAtTime(args.time)),
                             _intensity->getValueAtTime(args.time));
        processor.setRenderWindow(args.renderWindow);
        processor.process();
    }

    bool isIdentity(const OFX::IsIdentityArguments& args, OFX::Clip*& identityClip,
                    double& identityTime) override
    {
        if (!_enabled->getValueAtTime(args.time) ||
            _intensity->getValueAtTime(args.time) == 0.0) {
            identityClip = _srcClip;
            identityTime = args.time;
            return true;
        }
        return false;
    }

    bool getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args,
                               OfxRectD& rod) override
    {
        if (!_srcClip->isConnected()) {
            return false;
        }
        rod = _srcClip->getRegionOfDefinition(args.time);
        return true;
    }

private:
    OFX::Clip* _dstClip;
    OFX::Clip* _srcClip;
    OFX::BooleanParam* _enabled;
    OFX::IntParam* _thickness;
    OFX::DoubleParam* _intensity;
};

class CrosshairOverlayPluginFactory
    : public OFX::PluginFactoryHelper<CrosshairOverlayPluginFactory> {
public:
    CrosshairOverlayPluginFactory()
        : OFX::PluginFactoryHelper<CrosshairOverlayPluginFactory>(kPluginIdentifier,
                                                             kVersionMajor,
                                                             kVersionMinor)
    {
    }

    void describe(OFX::ImageEffectDescriptor& desc) override
    {
        desc.setLabels(kPluginName, kPluginName, kPluginName);
        desc.setPluginGrouping("OFX Plugin Developer");
        desc.setPluginDescription("Draws a crosshair over the source frame with "
                                  "thickness and intensity controls. The reference "
                                  "overlay plug-in.");

        desc.addSupportedContext(OFX::eContextFilter);
        desc.addSupportedContext(OFX::eContextGeneral);
        desc.addSupportedBitDepth(OFX::eBitDepthFloat);

        desc.setSingleInstance(false);
        desc.setHostFrameThreading(false);
        desc.setSupportsMultiResolution(false);
        desc.setSupportsTiles(false);
        desc.setTemporalClipAccess(false);
        desc.setRenderTwiceAlways(false);
        desc.setSupportsMultipleClipPARs(false);
        desc.setSupportsMultipleClipDepths(false);
        desc.setRenderThreadSafety(OFX::eRenderInstanceSafe);

        try {
            desc.getPropertySet().propSetString(kOfxImageEffectPropCPURenderSupported, "true");
        } catch (const OFX::Exception::PropertyUnknownToHost&) {
        } catch (const OFX::Exception::Suite& e) {
            if (e.status() != kOfxStatErrMissingHostFeature) {
                throw;
            }
        }
        try {
            desc.getPropertySet().propSetString(kOfxImageEffectPropNoSpatialAwareness, "true");
        } catch (const OFX::Exception::PropertyUnknownToHost&) {
        } catch (const OFX::Exception::Suite& e) {
            if (e.status() != kOfxStatErrMissingHostFeature) {
                throw;
            }
        }
    }

    void describeInContext(OFX::ImageEffectDescriptor& desc, OFX::ContextEnum context) override
    {
        if (context != OFX::eContextFilter && context != OFX::eContextGeneral) {
            OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
        }

        OFX::ClipDescriptor* srcClip = desc.defineClip(kOfxImageEffectSimpleSourceClipName);
        srcClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        srcClip->setTemporalClipAccess(false);
        srcClip->setSupportsTiles(false);
        srcClip->setIsMask(false);

        OFX::ClipDescriptor* dstClip = desc.defineClip(kOfxImageEffectOutputClipName);
        dstClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        dstClip->setSupportsTiles(false);

        OFX::PageParamDescriptor* page = desc.definePageParam("Controls");

        OFX::BooleanParamDescriptor* enabled = desc.defineBooleanParam(kParamEnabled);
        enabled->setLabels("Enabled", "Enabled", "Enabled");
        enabled->setScriptName(kParamEnabled);
        enabled->setHint("Draw the crosshair; off is the identity");
        enabled->setDefault(false);
        page->addChild(*enabled);

        OFX::IntParamDescriptor* thickness = desc.defineIntParam(kParamThickness);
        thickness->setLabels("Thickness", "Thickness", "Thickness");
        thickness->setScriptName(kParamThickness);
        thickness->setHint("Crosshair line width in pixels, 1 to 16");
        thickness->setDefault(1);
        thickness->setRange(1, 16);
        thickness->setDisplayRange(1, 8);
        page->addChild(*thickness);

        OFX::DoubleParamDescriptor* intensity = desc.defineDoubleParam(kParamIntensity);
        intensity->setLabels("Intensity", "Intensity", "Intensity");
        intensity->setScriptName(kParamIntensity);
        intensity->setHint("Blend from source (0) to white crosshair (1)");
        intensity->setDefault(0.75);
        intensity->setRange(0.0, 1.0);
        intensity->setDisplayRange(0.0, 1.0);
        intensity->setIncrement(0.01);
        intensity->setDoubleType(OFX::eDoubleTypeScale);
        page->addChild(*intensity);
    }

    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle,
                                     OFX::ContextEnum context) override
    {
        (void)context;
        return new CrosshairOverlayPlugin(handle);
    }
};

} // namespace

void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static CrosshairOverlayPluginFactory factory;
    ids.push_back(&factory);
}
