// SPDX-License-Identifier: BSD-3-Clause
//
// Three wrong-by-design OFX filters for testing hosts (testing-layers.md
// §13). Each one breaks a different host assumption:
//
//   HostileIdentityLeftHalf        isIdentity is true only for a window wholly
//                                  left of the midpoint; a host that reuses that
//                                  answer for a right or full window skips a
//                                  render that was not a copy.
//   HostileGarbageOutsideWindow    writes magenta outside the render window but
//                                  inside the destination bounds; a host that
//                                  reads the whole destination sees pixels it did
//                                  not ask for.
//   HostileInfiniteRoI             answers GetRegionsOfInterest with the infinite
//                                  sentinel rectangle; a host that does not clip
//                                  it to the source RoD hangs, allocates wildly or
//                                  crashes.
//
// They are deliberately NOT good plug-ins: no parameters, one RGBA32F format,
// Filter context only, single source and output clip. testkit/hostile/README.md
// states the result each must provoke, and hostile_test.cpp drives them.

#include <algorithm>
#include <cmath>
#include <cstring>
#include <memory>

#include "ofxsImageEffect.h"

namespace {

constexpr const char* kPluginIdentityId =
    "com.ofxplugindeveloper.hostile.identitylefthalf";
constexpr const char* kPluginGarbageId =
    "com.ofxplugindeveloper.hostile.garbageoutside";
constexpr const char* kPluginInfiniteRoiId =
    "com.ofxplugindeveloper.hostile.infinitroi";

constexpr int kComponents = 4;

class HostileBase : public OFX::ImageEffect {
public:
    explicit HostileBase(OfxImageEffectHandle handle)
        : OFX::ImageEffect(handle)
        , _dstClip(fetchClip(kOfxImageEffectOutputClipName))
        , _srcClip(fetchClip(kOfxImageEffectSimpleSourceClipName))
    {
        if (_dstClip == nullptr || _srcClip == nullptr) {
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
        if (src->getPixelDepth() != OFX::eBitDepthFloat ||
            src->getPixelComponents() != OFX::ePixelComponentRGBA ||
            dst->getPixelDepth() != OFX::eBitDepthFloat ||
            dst->getPixelComponents() != OFX::ePixelComponentRGBA) {
            OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
        }
        const OfxRectI& sb = src->getBounds();
        const OfxRectI& db = dst->getBounds();
        if (args.renderWindow.x1 < sb.x1 || args.renderWindow.y1 < sb.y1 ||
            args.renderWindow.x2 > sb.x2 || args.renderWindow.y2 > sb.y2 ||
            args.renderWindow.x1 < db.x1 || args.renderWindow.y1 < db.y1 ||
            args.renderWindow.x2 > db.x2 || args.renderWindow.y2 > db.y2) {
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        }
        draw(args, *dst, *src);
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

    bool isIdentity(const OFX::IsIdentityArguments&, OFX::Clip*&, double&) override
    {
        return false;
    }

protected:
    virtual void draw(const OFX::RenderArguments& args, OFX::Image& dst, OFX::Image& src) = 0;

    static void copyWindow(const OFX::RenderArguments& args, OFX::Image& dst, OFX::Image& src)
    {
        const OfxRectI& w = args.renderWindow;
        for (int y = w.y1; y < w.y2; ++y) {
            float* dstRow = static_cast<float*>(dst.getPixelAddress(w.x1, y));
            const float* srcRow = static_cast<const float*>(src.getPixelAddress(w.x1, y));
            if (dstRow == nullptr || srcRow == nullptr) {
                OFX::throwSuiteStatusException(kOfxStatErrValue);
            }
            std::memcpy(dstRow, srcRow,
                        static_cast<size_t>(w.x2 - w.x1) * kComponents * sizeof(float));
        }
    }

    OFX::Clip* _dstClip;
    OFX::Clip* _srcClip;
};

class IdentityLeftHalfPlugin : public HostileBase {
public:
    explicit IdentityLeftHalfPlugin(OfxImageEffectHandle handle)
        : HostileBase(handle)
    {
    }

    bool isIdentity(const OFX::IsIdentityArguments& args, OFX::Clip*& identityClip,
                    double& identityTime) override
    {
        if (!_srcClip->isConnected()) {
            return false;
        }
        const OfxRectD rod = _srcClip->getRegionOfDefinition(args.time);
        const double mid = (rod.x1 + rod.x2) * 0.5;
        // Only the part of the frame whose x range is wholly left of the
        // midpoint is untouched. A full frame or right-hand tile is not.
        if (args.renderWindow.x2 <= mid) {
            identityClip = _srcClip;
            identityTime = args.time;
            return true;
        }
        return false;
    }

protected:
    void draw(const OFX::RenderArguments& args, OFX::Image& dst, OFX::Image& src) override
    {
        const OfxRectI& w = args.renderWindow;
        const OfxRectD rod = _srcClip->getRegionOfDefinition(args.time);
        const double mid = (rod.x1 + rod.x2) * 0.5;
        for (int y = w.y1; y < w.y2; ++y) {
            float* dstRow = static_cast<float*>(dst.getPixelAddress(w.x1, y));
            const float* srcRow = static_cast<const float*>(src.getPixelAddress(w.x1, y));
            if (dstRow == nullptr || srcRow == nullptr) {
                OFX::throwSuiteStatusException(kOfxStatErrValue);
            }
            for (int x = w.x1; x < w.x2; ++x, dstRow += kComponents, srcRow += kComponents) {
                if (static_cast<double>(x) < mid) {
                    std::memcpy(dstRow, srcRow, kComponents * sizeof(float));
                } else {
                    dstRow[0] = 1.0f - srcRow[0];
                    dstRow[1] = 1.0f - srcRow[1];
                    dstRow[2] = 1.0f - srcRow[2];
                    dstRow[3] = srcRow[3];
                }
            }
        }
    }
};

class GarbageOutsideWindowPlugin : public HostileBase {
public:
    explicit GarbageOutsideWindowPlugin(OfxImageEffectHandle handle)
        : HostileBase(handle)
    {
    }

protected:
    void draw(const OFX::RenderArguments& args, OFX::Image& dst, OFX::Image& src) override
    {
        const OfxRectI& db = dst.getBounds();
        // A host is supposed to read only the render window. Everything else in
        // the destination is poisoned, so a host that reads the full frame sees
        // magenta at the corners.
        for (int y = db.y1; y < db.y2; ++y) {
            float* row = static_cast<float*>(dst.getPixelAddress(db.x1, y));
            if (row == nullptr) {
                OFX::throwSuiteStatusException(kOfxStatErrValue);
            }
            for (int x = db.x1; x < db.x2; ++x, row += kComponents) {
                row[0] = 1.0f;
                row[1] = 0.0f;
                row[2] = 1.0f;
                row[3] = 1.0f;
            }
        }
        copyWindow(args, dst, src);
    }
};

class InfiniteRoiPlugin : public HostileBase {
public:
    explicit InfiniteRoiPlugin(OfxImageEffectHandle handle)
        : HostileBase(handle)
    {
    }

    void getRegionsOfInterest(const OFX::RegionsOfInterestArguments&,
                              OFX::RegionOfInterestSetter& rois) override
    {
        if (!_srcClip->isConnected()) {
            return;
        }
        OfxRectD rod;
        rod.x1 = static_cast<double>(kOfxFlagInfiniteMin);
        rod.y1 = static_cast<double>(kOfxFlagInfiniteMin);
        rod.x2 = static_cast<double>(kOfxFlagInfiniteMax);
        rod.y2 = static_cast<double>(kOfxFlagInfiniteMax);
        rois.setRegionOfInterest(*_srcClip, rod);
    }

protected:
    void draw(const OFX::RenderArguments& args, OFX::Image& dst, OFX::Image& src) override
    {
        copyWindow(args, dst, src);
    }
};

// One concrete factory type per plug-in: the Support library's
// FactoryMainEntryHelper keeps its UID in a per-type static, so three instances
// of one factory class overwrite each other and every action routes to the last
// one (measured: all three ids collapsed and the first describeInContext
// crashed). The CRTP parameter makes each factory a distinct type and static.
template <class Plugin>
class HostileFactory : public OFX::PluginFactoryHelper<HostileFactory<Plugin>> {
public:
    HostileFactory(const char* id, const char* name, const char* description)
        : OFX::PluginFactoryHelper<HostileFactory<Plugin>>(id, 1, 0)
        , _name(name)
        , _description(description)
    {
    }

    void describe(OFX::ImageEffectDescriptor& desc) override
    {
        desc.setLabels(_name, _name, _name);
        desc.setPluginGrouping("OFX Plugin Developer Hostile");
        desc.setPluginDescription(_description);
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
    }

    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle, OFX::ContextEnum) override
    {
        return new Plugin(handle);
    }

private:
    const char* _name;
    const char* _description;
};

} // namespace

void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static HostileFactory<IdentityLeftHalfPlugin> identity(
        kPluginIdentityId, "Hostile Identity Left Half",
        "Wrong by design: isIdentity is true only for a window wholly left of "
        "the midpoint, and render inverts the right half.");
    static HostileFactory<GarbageOutsideWindowPlugin> garbage(
        kPluginGarbageId, "Hostile Garbage Outside Window",
        "Wrong by design: writes magenta outside the render window but inside "
        "the destination bounds.");
    static HostileFactory<InfiniteRoiPlugin> infinite(
        kPluginInfiniteRoiId, "Hostile Infinite RoI",
        "Wrong by design: asks for the infinite sentinel rectangle as its "
        "source region of interest.");
    ids.push_back(&identity);
    ids.push_back(&garbage);
    ids.push_back(&infinite);
}
