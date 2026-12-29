// SPDX-License-Identifier: BSD-3-Clause
//
// The reference compositing plug-in: a pointwise colour composite. It blends
// the source RGB with a constant colour by an opacity amount, and leaves alpha
// unchanged:
//
//   output.rgb   = src.rgb * (1 - opacity) + colour * opacity
//   output.alpha = src.alpha
//
// It is the smallest complete example of the compositing category with the
// shared fake-host Source/Output contract: two clips, four double parameters
// (red, green, blue, opacity), no second clip, no temporal access and no
// spatial neighbour reads. At opacity 0 it is the identity, so a host can skip
// the render; any non-zero opacity makes it render.
//
// The test ladder (test/) compares a non-constant source against goldens for a
// half blend and a full overlay, and checks that the unblended golden fails.
#include <memory>

#include "ofxsImageEffect.h"
#include "ofxsProcessing.h"
#include "ofxGPURender.h"

namespace {

constexpr int kVersionMajor = 1;
constexpr int kVersionMinor = 0;

const char* const kPluginIdentifier = "com.ofxplugindeveloper.colourcomposite";
const char* const kPluginName = "Colour Composite";
const char* const kParamRed = "red";
const char* const kParamGreen = "green";
const char* const kParamBlue = "blue";
const char* const kParamOpacity = "opacity";

constexpr int kComponents = 4;

void blendPixel(float* dst, const float* src, float opacity, float red, float green,
                float blue)
{
    const float keep = 1.0f - opacity;
    dst[0] = src[0] * keep + red * opacity;
    dst[1] = src[1] * keep + green * opacity;
    dst[2] = src[2] * keep + blue * opacity;
    dst[3] = src[3];
}

class ColourCompositeProcessor : public OFX::ImageProcessor {
public:
    explicit ColourCompositeProcessor(OFX::ImageEffect& effect)
        : OFX::ImageProcessor(effect)
        , _src(nullptr)
        , _red(0.0f)
        , _green(0.0f)
        , _blue(0.0f)
        , _opacity(0.0f)
    {
    }

    void setSrc(OFX::Image* src) { _src = src; }
    void setColour(double red, double green, double blue, double opacity)
    {
        _red = static_cast<float>(red);
        _green = static_cast<float>(green);
        _blue = static_cast<float>(blue);
        _opacity = static_cast<float>(opacity);
    }

    void multiThreadProcessImages(OfxRectI window) override
    {
        for (int y = window.y1; y < window.y2; ++y) {
            if (_effect.abort()) {
                break;
            }
            float* dstRow = static_cast<float*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            for (int x = window.x1; x < window.x2; ++x, dstRow += kComponents) {
                const float* srcPixel =
                    static_cast<const float*>(_src->getPixelAddress(x, y));
                if (srcPixel == nullptr) {
                    for (int c = 0; c < kComponents; ++c) {
                        dstRow[c] = 0.0f;
                    }
                    continue;
                }
                blendPixel(dstRow, srcPixel, _opacity, _red, _green, _blue);
            }
        }
    }

private:
    OFX::Image* _src;
    float _red;
    float _green;
    float _blue;
    float _opacity;
};

class ColourCompositePlugin : public OFX::ImageEffect {
public:
    explicit ColourCompositePlugin(OfxImageEffectHandle handle)
        : OFX::ImageEffect(handle)
        , _dstClip(nullptr)
        , _srcClip(nullptr)
        , _red(nullptr)
        , _green(nullptr)
        , _blue(nullptr)
        , _opacity(nullptr)
    {
        _dstClip = fetchClip(kOfxImageEffectOutputClipName);
        _srcClip = fetchClip(kOfxImageEffectSimpleSourceClipName);
        _red = fetchDoubleParam(kParamRed);
        _green = fetchDoubleParam(kParamGreen);
        _blue = fetchDoubleParam(kParamBlue);
        _opacity = fetchDoubleParam(kParamOpacity);
        if (_dstClip == nullptr || _srcClip == nullptr || _red == nullptr ||
            _green == nullptr || _blue == nullptr || _opacity == nullptr) {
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

        ColourCompositeProcessor processor(*this);
        processor.setDstImg(dst.get());
        processor.setSrc(src.get());
        processor.setColour(_red->getValueAtTime(args.time),
                            _green->getValueAtTime(args.time),
                            _blue->getValueAtTime(args.time),
                            _opacity->getValueAtTime(args.time));
        processor.setRenderWindow(args.renderWindow);
        processor.process();
    }

    bool isIdentity(const OFX::IsIdentityArguments& args, OFX::Clip*& identityClip,
                    double& identityTime) override
    {
        if (_opacity->getValueAtTime(args.time) == 0.0) {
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
    OFX::DoubleParam* _red;
    OFX::DoubleParam* _green;
    OFX::DoubleParam* _blue;
    OFX::DoubleParam* _opacity;
};

class ColourCompositePluginFactory
    : public OFX::PluginFactoryHelper<ColourCompositePluginFactory> {
public:
    ColourCompositePluginFactory()
        : OFX::PluginFactoryHelper<ColourCompositePluginFactory>(kPluginIdentifier,
                                                                kVersionMajor,
                                                                kVersionMinor)
    {
    }

    void describe(OFX::ImageEffectDescriptor& desc) override
    {
        desc.setLabels(kPluginName, kPluginName, kPluginName);
        desc.setPluginGrouping("OFX Plugin Developer");
        desc.setPluginDescription("Blends the source frame with a constant colour by "
                                  "opacity. The reference compositing plug-in.");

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

        OFX::DoubleParamDescriptor* red = desc.defineDoubleParam(kParamRed);
        red->setLabels("Red", "Red", "Red");
        red->setScriptName(kParamRed);
        red->setHint("Red component of the constant colour, 0 to 1");
        red->setDefault(0.0);
        red->setRange(0.0, 1.0);
        red->setDisplayRange(0.0, 1.0);
        red->setIncrement(0.01);
        red->setDoubleType(OFX::eDoubleTypePlain);
        page->addChild(*red);

        OFX::DoubleParamDescriptor* green = desc.defineDoubleParam(kParamGreen);
        green->setLabels("Green", "Green", "Green");
        green->setScriptName(kParamGreen);
        green->setHint("Green component of the constant colour, 0 to 1");
        green->setDefault(0.0);
        green->setRange(0.0, 1.0);
        green->setDisplayRange(0.0, 1.0);
        green->setIncrement(0.01);
        green->setDoubleType(OFX::eDoubleTypePlain);
        page->addChild(*green);

        OFX::DoubleParamDescriptor* blue = desc.defineDoubleParam(kParamBlue);
        blue->setLabels("Blue", "Blue", "Blue");
        blue->setScriptName(kParamBlue);
        blue->setHint("Blue component of the constant colour, 0 to 1");
        blue->setDefault(0.0);
        blue->setRange(0.0, 1.0);
        blue->setDisplayRange(0.0, 1.0);
        blue->setIncrement(0.01);
        blue->setDoubleType(OFX::eDoubleTypePlain);
        page->addChild(*blue);

        OFX::DoubleParamDescriptor* opacity = desc.defineDoubleParam(kParamOpacity);
        opacity->setLabels("Opacity", "Opacity", "Opacity");
        opacity->setScriptName(kParamOpacity);
        opacity->setHint("Mix from source (0, identity) to constant colour (1)");
        opacity->setDefault(0.0);
        opacity->setRange(0.0, 1.0);
        opacity->setDisplayRange(0.0, 1.0);
        opacity->setIncrement(0.01);
        opacity->setDoubleType(OFX::eDoubleTypeScale);
        page->addChild(*opacity);
    }

    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle,
                                     OFX::ContextEnum context) override
    {
        (void)context;
        return new ColourCompositePlugin(handle);
    }
};

} // namespace

void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static ColourCompositePluginFactory factory;
    ids.push_back(&factory);
}
