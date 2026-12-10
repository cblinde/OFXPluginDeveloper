// SPDX-License-Identifier: BSD-3-Clause
//
// The generator reference: a plug-in that invents a frame instead of changing
// one. It is the smallest module that differs from templates/minimal-ofx in the
// four places a generator has no filter to copy:
//
//   1. it adds eContextGenerator and declares no source clip;
//   2. getRegionOfDefinition answers from the project format (or from the two
//      canvas parameters), because there is no input region to copy;
//   3. isIdentity is always false - there is no pass-through frame to hand back,
//      so the cheapest optimisation a filter has does not exist here;
//   4. render fills every pixel of the window, because no source is there to be
//      left alone.
//
// It also shows the row mapping that a filter never notices: the composition is
// built top-down in this file's own buffer, and row 0 of that buffer is written
// to the host's *highest* row (`bounds.y2 - 1`). A generator that writes its
// row 0 at `y1` draws the whole page upside down and every coverage or colour
// check still passes (references/generators.md §4, and the harness test in
// test/run-tests.sh turns the frame over if the mapping is wrong).
//
// references/generators.md is the document for this file; the build rules are
// the same as the reference filter's (references/cmake-and-linking.md).
#include <algorithm>
#include <cmath>
#include <cstring>
#include <memory>
#include <vector>

#include "ofxsImageEffect.h"
// OFX::ImageProcessor is not declared in ofxsImageEffect.h; this template does
// not use it (a generator fills the destination itself), and ofxsProcessing.h
// is not included on purpose: the render below is one loop over a scratch
// buffer, not a pixel processor.
#include "ofxGPURender.h"

namespace {

constexpr int kVersionMajor = 1;
constexpr int kVersionMinor = 0;

const char* const kPluginIdentifier = "com.ofxplugindeveloper.solidgradient";
const char* const kPluginName = "Solid Gradient";

const char* const kParamTopColor = "topColor";
const char* const kParamBottomColor = "bottomColor";
const char* const kMaskClipName = "Mask";

const char* const kParamCanvasWidth = "canvasWidth";
const char* const kParamCanvasHeight = "canvasHeight";

/// RGBA32F: four floats per pixel. The generator declares float only, and
/// render() refuses anything else instead of casting through the wrong type
/// (references/pixel-formats-and-pitch.md §3 lists the four write paths).
constexpr int kComponents = 4;

// ---------------------------------------------------------------------------
// The composition: top-down, in this file's own buffer
// ---------------------------------------------------------------------------

/// One row of the composition, top row first. `t` runs 0 at the top of the
/// window to 1 at its bottom, which is the opposite of the host's y axis and is
/// exactly why the blit below subtracts.
struct Row {
    float rgba[kComponents];
};

Row blend(const double top[3], const double bottom[3], double t)
{
    Row row{};
    for (int c = 0; c < 3; ++c) {
        row.rgba[c] = static_cast<float>(top[c] + (bottom[c] - top[c]) * t);
    }
    row.rgba[3] = 1.0f;   // a generator owns the matte; there is no source alpha
    return row;
}

// ---------------------------------------------------------------------------
// Effect instance
// ---------------------------------------------------------------------------

class SolidGradientPlugin : public OFX::ImageEffect {
public:
    explicit SolidGradientPlugin(OfxImageEffectHandle handle)
        : OFX::ImageEffect(handle)
        , _dstClip(nullptr)
        , _srcClip(nullptr)
        , _maskClip(nullptr)
        , _topColor(nullptr)
        , _bottomColor(nullptr)
        , _canvasWidth(nullptr)
        , _canvasHeight(nullptr)
    {
        _dstClip = fetchClip(kOfxImageEffectOutputClipName);
        // Declared above, so the fetch is legal; nothing reads it. A generator
        // that does use the optional clip (a matte, a matte source, a page
        // reference) asks isConnected() at render time, never here.
        _srcClip = fetchClip(kOfxImageEffectSimpleSourceClipName);
        // Optional, so a fetch is legal whether or not a host connected it; the
        // question "is there a mask this render" is asked in render(), never
        // here (references/generators.md §2).
        _maskClip = fetchClip(kMaskClipName);
        _topColor = fetchRGBParam(kParamTopColor);
        _bottomColor = fetchRGBParam(kParamBottomColor);
        _canvasWidth = fetchIntParam(kParamCanvasWidth);
        _canvasHeight = fetchIntParam(kParamCanvasHeight);
        if (_dstClip == nullptr) {
            OFX::throwSuiteStatusException(kOfxStatErrMissingHostFeature);
        }
        if (_topColor == nullptr || _bottomColor == nullptr ||
            _canvasWidth == nullptr || _canvasHeight == nullptr) {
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

        // A host may hand a render window the destination does not cover (a
        // proxy, a crop, a wrong bounds). Refusing here is a status the host can
        // report; writing outside it is a corrupt frame somewhere else.
        const OfxRectI& db = dst->getBounds();
        if (args.renderWindow.x1 < db.x1 || args.renderWindow.y1 < db.y1 ||
            args.renderWindow.x2 > db.x2 || args.renderWindow.y2 > db.y2) {
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        }

        const int width = args.renderWindow.x2 - args.renderWindow.x1;
        const int height = args.renderWindow.y2 - args.renderWindow.y1;
        if (width <= 0 || height <= 0) {
            return;                     // nothing to draw, and not an error
        }

        double top[3] = {0.0, 0.0, 0.0};
        double bottom[3] = {0.0, 0.0, 0.0};
        _topColor->getValueAtTime(args.time, top[0], top[1], top[2]);
        _bottomColor->getValueAtTime(args.time, bottom[0], bottom[1], bottom[2]);

        // The mask, when this render has one. A connected clip whose image the
        // host cannot deliver is a failed frame, not a fallback: report it and
        // write nothing (SKILL.md §1 rule 10).
        std::unique_ptr<OFX::Image> mask;
        bool maskIsAlpha = false;
        OfxRectI maskBounds{0, 0, 0, 0};
        if (_maskClip != nullptr && _maskClip->isConnected()) {
            mask.reset(_maskClip->fetchImage(args.time));
            if (mask == nullptr) {
                if (abort()) {
                    return;
                }
                OFX::throwSuiteStatusException(kOfxStatFailed);
            }
            if (mask->getPixelDepth() != OFX::eBitDepthFloat) {
                OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
            }
            // Which set of components this render's mask carries is the host's
            // answer, not the descriptor's: Alpha is one channel per pixel,
            // RGBA is four and the mask is the alpha one.
            const OFX::PixelComponentEnum components = _maskClip->getPixelComponents();
            if (components != OFX::ePixelComponentAlpha &&
                components != OFX::ePixelComponentRGBA) {
                OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
            }
            maskIsAlpha = components == OFX::ePixelComponentAlpha;
            maskBounds = mask->getBounds();
        }

        // Compose top-down: element 0 of this buffer is the top of the window.
        // With a mask, every channel is scaled by it - the output is premultiplied,
        // so the colour follows the matte as well as the alpha.
        //
        // The window and the mask's bounds are both canonical coordinates, and the
        // two are comparable only because this plug-in declares
        // setSupportsMultipleClipPARs(false): the mask's pixel aspect ratio is the
        // output's. A plug-in that allows several PARs has to scale by the ratio
        // here instead of comparing pixel positions.
        std::vector<float> scratch(static_cast<size_t>(width) * height * kComponents);
        for (int r = 0; r < height; ++r) {
            if (abort()) {
                return;
            }
            const double t = height > 1 ? static_cast<double>(r) / (height - 1) : 0.0;
            const Row row = blend(top, bottom, t);
            float* out = scratch.data() + static_cast<size_t>(r) * width * kComponents;
            for (int x = 0; x < width; ++x) {
                float rgba[kComponents] = {row.rgba[0], row.rgba[1], row.rgba[2], row.rgba[3]};
                if (mask) {
                    const int frameX = args.renderWindow.x1 + x;
                    const int frameY = args.renderWindow.y2 - 1 - r;
                    float m = 0.0f;
                    if (frameX >= maskBounds.x1 && frameX < maskBounds.x2 &&
                        frameY >= maskBounds.y1 && frameY < maskBounds.y2) {
                        // The mask's own address: getPixelAddress() carries its own
                        // rowBytes, never the output's.
                        const float* mp = static_cast<const float*>(mask->getPixelAddress(frameX, frameY));
                        if (mp == nullptr) {
                            OFX::throwSuiteStatusException(kOfxStatErrValue);
                        }
                        m = maskIsAlpha ? mp[0] : mp[3];
                    }
                    // Outside the mask's bounds the sample is 0: a mask that does
                    // not cover a pixel leaves it unmasked.
                    for (int c = 0; c < kComponents; ++c) {
                        rgba[c] *= m;
                    }
                }
                std::memcpy(out + x * kComponents, rgba, sizeof(rgba));
            }
        }

        // Blit through the host's pitch, one row at a time. The mapping is the
        // whole point: scratch row r is the top of the window, and the host's
        // (y - bounds.y1) - 1 row from the bottom is where it goes. Do not
        // assume rowBytes == width * 4, and do not walk a negative pitch
        // backwards: getPixelAddress() already answers the first pixel of row y.
        for (int r = 0; r < height; ++r) {
            if (abort()) {
                return;
            }
            const int y = args.renderWindow.y2 - 1 - r;
            float* dstRow = static_cast<float*>(dst->getPixelAddress(args.renderWindow.x1, y));
            if (dstRow == nullptr) {
                OFX::throwSuiteStatusException(kOfxStatErrValue);
            }
            const float* srcRow = scratch.data() + static_cast<size_t>(r) * width * kComponents;
            std::memcpy(dstRow, srcRow, static_cast<size_t>(width) * kComponents * sizeof(float));
        }
    }

    /// A generator has no source to hand back, so this is always false. It is
    /// still overridden: a host asks, and the answer is part of the contract
    /// (a filter that forgets it is slower; a generator that answers true here
    /// hands the host an undefined clip).
    bool isIdentity(const OFX::IsIdentityArguments&, OFX::Clip*&, double&) override
    {
        return false;
    }

    bool getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args,
                               OfxRectD& rod) override
    {
        // There is no clip to ask. The project format is the answer a generator
        // is expected to give, and the two canvas parameters override it so the
        // effect can be placed on a page larger or smaller than the sequence.
        OfxPointD size = getProjectSize();
        const int canvasWidth = _canvasWidth->getValueAtTime(args.time);
        const int canvasHeight = _canvasHeight->getValueAtTime(args.time);
        if (canvasWidth > 0) {
            size.x = canvasWidth;
        }
        if (canvasHeight > 0) {
            size.y = canvasHeight;
        }
        double par = getProjectPixelAspectRatio();
        if (!(par > 0.0)) {
            par = 1.0;                  // a host that answers 0 must not divide
        }
        rod.x1 = 0.0;
        rod.y1 = 0.0;
        rod.x2 = size.x / par;
        rod.y2 = size.y;
        // false means "unknown, use the clip": a generator has no clip, so it
        // answers true only when the size is real.
        return rod.x2 > 0.0 && rod.y2 > 0.0;
    }

private:
    OFX::Clip* _dstClip;
    OFX::Clip* _srcClip;
    OFX::Clip* _maskClip;
    OFX::RGBParam* _topColor;
    OFX::RGBParam* _bottomColor;
    OFX::IntParam* _canvasWidth;
    OFX::IntParam* _canvasHeight;
};

// ---------------------------------------------------------------------------
// Factory
// ---------------------------------------------------------------------------

class SolidGradientPluginFactory : public OFX::PluginFactoryHelper<SolidGradientPluginFactory> {
public:
    SolidGradientPluginFactory()
        : OFX::PluginFactoryHelper<SolidGradientPluginFactory>(kPluginIdentifier, kVersionMajor, kVersionMinor)
    {
    }

    void describe(OFX::ImageEffectDescriptor& desc) override
    {
        desc.setLabels(kPluginName, kPluginName, kPluginName);
        desc.setPluginGrouping("OFX Plugin Developer");
        desc.setPluginDescription("Fills the frame with a vertical gradient. The reference "
                                  "generator for this repository.");

        // Difference 1: the generator context, and no filter or general context.
        // A plug-in that declares both generator and filter is a different
        // design, and the clip sets differ between them.
        desc.addSupportedContext(OFX::eContextGenerator);
        desc.addSupportedBitDepth(OFX::eBitDepthFloat);

        desc.setSingleInstance(false);
        desc.setHostFrameThreading(false);
        // Composition happens on a whole page: tiled evaluation would rebuild
        // the same gradient per tile for no benefit, and multi-resolution would
        // need the layout re-derived per level.
        desc.setSupportsMultiResolution(false);
        desc.setSupportsTiles(false);
        desc.setTemporalClipAccess(false);
        desc.setRenderTwiceAlways(false);
        desc.setSupportsMultipleClipPARs(false);
        desc.setSupportsMultipleClipDepths(false);
        desc.setRenderThreadSafety(OFX::eRenderInstanceSafe);

        // OFX 1.5.1 properties a host may not know. An unguarded write takes the
        // whole descriptor down: Resolve 21.2.0.5 answers kOfxStatErrUnknown,
        // describe fails and the plug-in never loads (measured 2026-11-27 on the
        // filter template; see templates/minimal-ofx/src/Plugin.cpp).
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
        if (context != OFX::eContextGenerator) {
            OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
        }

        // Difference 1, continued: the source clip still has to be *declared*
        // - the SDK's own generator says so in one line, "there has to be an
        // input clip, even for generators" (.ofx-ref/Support/Plugins/Generator/noise.cpp:253)
        // - but it is optional, so a host may place the effect with nothing
        // connected to it. `fetchClip()` throws for a clip that was never
        // declared, so the declaration is also what makes the constructor's
        // fetch safe. references/generators.md §2 has the mask variant.
        OFX::ClipDescriptor* srcClip = desc.defineClip(kOfxImageEffectSimpleSourceClipName);
        srcClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        srcClip->setTemporalClipAccess(false);
        srcClip->setSupportsTiles(false);
        srcClip->setIsMask(false);
        srcClip->setOptional(true);

        OFX::ClipDescriptor* dstClip = desc.defineClip(kOfxImageEffectOutputClipName);
        dstClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        dstClip->setSupportsTiles(false);

        // The mask: one more clip, declared the way OFX declares a mask -
        // setIsMask(true) - and optional, because a generator draws without one.
        // It supports the two component sets a host really publishes a mask in:
        // Alpha (one channel per pixel) and RGBA (four, the mask in the alpha
        // channel). Which one this render carries is asked at render time
        // (references/generators.md §2).
        OFX::ClipDescriptor* maskClip = desc.defineClip(kMaskClipName);
        maskClip->addSupportedComponent(OFX::ePixelComponentAlpha);
        maskClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        maskClip->setTemporalClipAccess(false);
        maskClip->setSupportsTiles(false);
        maskClip->setIsMask(true);
        maskClip->setOptional(true);

        OFX::PageParamDescriptor* page = desc.definePageParam("Controls");

        OFX::RGBParamDescriptor* topColor = desc.defineRGBParam(kParamTopColor);
        topColor->setLabels("Top Colour", "Top Colour", "Top Colour");
        topColor->setScriptName(kParamTopColor);
        topColor->setHint("Colour of the first row of the frame");
        topColor->setDefault(0.10, 0.20, 0.40);
        page->addChild(*topColor);

        OFX::RGBParamDescriptor* bottomColor = desc.defineRGBParam(kParamBottomColor);
        bottomColor->setLabels("Bottom Colour", "Bottom Colour", "Bottom Colour");
        bottomColor->setScriptName(kParamBottomColor);
        bottomColor->setHint("Colour of the last row of the frame");
        bottomColor->setDefault(0.85, 0.55, 0.15);
        page->addChild(*bottomColor);

        // 0 means "use the project format". Both parameters are in pixels, which
        // keeps the RoD arithmetic in one place (getRegionOfDefinition above).
        OFX::IntParamDescriptor* canvasWidth = desc.defineIntParam(kParamCanvasWidth);
        canvasWidth->setLabels("Canvas Width", "Canvas Width", "Canvas Width");
        canvasWidth->setScriptName(kParamCanvasWidth);
        canvasWidth->setHint("Page width in pixels; 0 follows the project format");
        canvasWidth->setDefault(0);
        canvasWidth->setRange(0, 32768);
        canvasWidth->setDisplayRange(0, 8192);
        page->addChild(*canvasWidth);

        OFX::IntParamDescriptor* canvasHeight = desc.defineIntParam(kParamCanvasHeight);
        canvasHeight->setLabels("Canvas Height", "Canvas Height", "Canvas Height");
        canvasHeight->setScriptName(kParamCanvasHeight);
        canvasHeight->setHint("Page height in pixels; 0 follows the project format");
        canvasHeight->setDefault(0);
        canvasHeight->setRange(0, 32768);
        canvasHeight->setDisplayRange(0, 8192);
        page->addChild(*canvasHeight);
    }

    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle, OFX::ContextEnum context) override
    {
        (void)context;
        return new SolidGradientPlugin(handle);
    }
};

} // namespace

////////////////////////////////////////////////////////////////////////////////
// Registration: the one hook
////////////////////////////////////////////////////////////////////////////////

void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static SolidGradientPluginFactory factory;
    ids.push_back(&factory);
}
