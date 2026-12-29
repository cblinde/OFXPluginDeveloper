// SPDX-License-Identifier: BSD-3-Clause
//
// The reference transform plug-in: a pixel-geometry effect. A filter changes the
// colour at (x, y); a transform changes which source pixel lands at (x, y). This
// template is the smallest complete example of that category:
//
//   * two clips and two integer parameters (offsetX, offsetY);
//   * output(x, y) reads the source at (x - dx, y - dy), clamped to the source
//     bounds so the frame stays filled;
//   * spatial awareness is left enabled: output(x, y) depends on a neighbour,
//     so it does not claim kOfxImageEffectPropNoSpatialAwareness;
//   * at zero offset isIdentity hands the source straight through, as a host
//     expects from a transform with no displacement.
//
// The test ladder (test/) compares a non-constant source against goldens for a
// shift and for an edge-clamped shift, and checks that a flipped golden fails.
#include <algorithm>
#include <memory>

#include "ofxsImageEffect.h"
// OFX::ImageProcessor is NOT declared in ofxsImageEffect.h; it lives in
// ofxsProcessing.h, which must be included explicitly.
#include "ofxsProcessing.h"
// kOfxImageEffectPropCPURenderSupported is declared in the GPU header.
#include "ofxGPURender.h"

namespace {

constexpr int kVersionMajor = 1;
constexpr int kVersionMinor = 0;

// Reverse-domain identifier, ASCII, no whitespace (ofxCore.h:104-109).
const char* const kPluginIdentifier = "com.ofxplugindeveloper.pantransform";
const char* const kPluginName = "Pan Transform";
const char* const kParamOffsetX = "offsetX";
const char* const kParamOffsetY = "offsetY";

/// RGBA32F: four floats per pixel.
constexpr int kComponents = 4;

////////////////////////////////////////////////////////////////////////////////
// Pixel work
////////////////////////////////////////////////////////////////////////////////

class PanTransformProcessor : public OFX::ImageProcessor {
public:
    explicit PanTransformProcessor(OFX::ImageEffect& effect)
        : OFX::ImageProcessor(effect)
        , _src(nullptr)
        , _offsetX(0)
        , _offsetY(0)
    {
    }

    void setSrc(OFX::Image* src) { _src = src; }
    void setOffset(int offsetX, int offsetY)
    {
        _offsetX = offsetX;
        _offsetY = offsetY;
    }

    void multiThreadProcessImages(OfxRectI window) override
    {
        const OfxRectI sb = _src->getBounds();
        if (sb.x2 <= sb.x1 || sb.y2 <= sb.y1) {
            return;
        }
        for (int y = window.y1; y < window.y2; ++y) {
            if (_effect.abort()) {
                break;
            }
            float* dstRow = static_cast<float*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            // The transform maps output pixels back to source pixels:
            // output(x, y) = source(x - offsetX, y - offsetY). A coordinate
            // outside the source bounds clamps to the nearest edge pixel, so
            // the frame is always filled instead of showing transparent bars.
            const int sy = std::clamp(y - _offsetY, sb.y1, sb.y2 - 1);
            for (int x = window.x1; x < window.x2; ++x, dstRow += kComponents) {
                const int sx = std::clamp(x - _offsetX, sb.x1, sb.x2 - 1);
                const float* srcPixel =
                    static_cast<const float*>(_src->getPixelAddress(sx, sy));
                if (srcPixel == nullptr) {
                    for (int c = 0; c < kComponents; ++c) {
                        dstRow[c] = 0.0f;
                    }
                    continue;
                }
                // A geometry operation moves every channel, including alpha,
                // together: it is the same sampled pixel, not a new colour.
                for (int c = 0; c < kComponents; ++c) {
                    dstRow[c] = srcPixel[c];
                }
            }
        }
    }

private:
    OFX::Image* _src;
    int _offsetX;
    int _offsetY;
};

////////////////////////////////////////////////////////////////////////////////
// Effect instance
////////////////////////////////////////////////////////////////////////////////

class PanTransformPlugin : public OFX::ImageEffect {
public:
    explicit PanTransformPlugin(OfxImageEffectHandle handle)
        : OFX::ImageEffect(handle)
        , _dstClip(nullptr)
        , _srcClip(nullptr)
        , _offsetX(nullptr)
        , _offsetY(nullptr)
    {
        _dstClip = fetchClip(kOfxImageEffectOutputClipName);
        _srcClip = fetchClip(kOfxImageEffectSimpleSourceClipName);
        _offsetX = fetchIntParam(kParamOffsetX);
        _offsetY = fetchIntParam(kParamOffsetY);
        if (_dstClip == nullptr || _srcClip == nullptr || _offsetX == nullptr ||
            _offsetY == nullptr) {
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

        // The destination window must sit inside both images; a host that
        // asks for pixels outside the image bounds gets a named failure, not a
        // partly written frame (see the reference filter template). Clamping
        // applies only to source coordinates the transform addresses inside a
        // legal window, never to a window that itself lies outside the images.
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

        PanTransformProcessor processor(*this);
        processor.setDstImg(dst.get());
        processor.setSrc(src.get());
        processor.setOffset(static_cast<int>(_offsetX->getValueAtTime(args.time)),
                            static_cast<int>(_offsetY->getValueAtTime(args.time)));
        processor.setRenderWindow(args.renderWindow);
        processor.process();
    }

    bool isIdentity(const OFX::IsIdentityArguments& args, OFX::Clip*& identityClip,
                    double& identityTime) override
    {
        // A transform with no displacement is a passthrough. Any non-zero
        // offset means the host must call render().
        if (_offsetX->getValueAtTime(args.time) == 0 &&
            _offsetY->getValueAtTime(args.time) == 0) {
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
    OFX::IntParam* _offsetX;
    OFX::IntParam* _offsetY;
};

////////////////////////////////////////////////////////////////////////////////
// Factory
////////////////////////////////////////////////////////////////////////////////

class PanTransformPluginFactory : public OFX::PluginFactoryHelper<PanTransformPluginFactory> {
public:
    PanTransformPluginFactory()
        : OFX::PluginFactoryHelper<PanTransformPluginFactory>(kPluginIdentifier, kVersionMajor,
                                                             kVersionMinor)
    {
    }

    void describe(OFX::ImageEffectDescriptor& desc) override
    {
        desc.setLabels(kPluginName, kPluginName, kPluginName);
        desc.setPluginGrouping("OFX Plugin Developer");
        desc.setPluginDescription("Shifts the source frame by whole pixels. The reference "
                                  "transform for this repository.");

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

        // CPU render capability, guarded against hosts that do not know the
        // OFX 1.5.1 property (the same guard as the reference filter: Resolve
        // 21.2.0.5 answers kOfxStatErrUnknown and an unguarded write fails
        // describe). kOfxImageEffectPropNoSpatialAwareness is deliberately NOT
        // written as "true": this plug-in reads a neighbour pixel, so it is
        // spatially aware.
        try {
            desc.getPropertySet().propSetString(kOfxImageEffectPropCPURenderSupported, "true");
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

        OFX::IntParamDescriptor* offsetX = desc.defineIntParam(kParamOffsetX);
        offsetX->setLabels("Offset X", "Offset X", "Offset X");
        offsetX->setScriptName(kParamOffsetX);
        offsetX->setHint("Horizontal shift in pixels; output(x, y) reads source(x - offsetX, y)");
        offsetX->setDefault(0);
        offsetX->setRange(-4096, 4096);
        offsetX->setDisplayRange(-512, 512);
        page->addChild(*offsetX);

        OFX::IntParamDescriptor* offsetY = desc.defineIntParam(kParamOffsetY);
        offsetY->setLabels("Offset Y", "Offset Y", "Offset Y");
        offsetY->setScriptName(kParamOffsetY);
        offsetY->setHint("Vertical shift in pixels; output(x, y) reads source(x, y - offsetY)");
        offsetY->setDefault(0);
        offsetY->setRange(-4096, 4096);
        offsetY->setDisplayRange(-512, 512);
        page->addChild(*offsetY);
    }

    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle, OFX::ContextEnum context) override
    {
        (void)context;
        return new PanTransformPlugin(handle);
    }
};

} // namespace

////////////////////////////////////////////////////////////////////////////////
// Registration: the one hook
////////////////////////////////////////////////////////////////////////////////
// The Support library calls this from OfxGetNumberOfPlugins()/OfxGetPlugin().
void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static PanTransformPluginFactory factory;
    ids.push_back(&factory);
}
