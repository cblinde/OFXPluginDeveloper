// SPDX-License-Identifier: BSD-3-Clause
//
// Host wrapper for an OpenFX plug-in that runs an ONNX model per frame.
#ifndef AIOFX_PLUGIN_H
#define AIOFX_PLUGIN_H

#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "ofxsImageEffect.h"
#include "Preset.h"

namespace aiofx {

class ModelRunner;

/// Runs a model over the render window, in one pass or in tiles.
///
/// This deliberately does NOT derive from OFX::ImageProcessor. That base class
/// exists to slice a frame across the host's CPU threads, which is the right
/// thing for a pixel loop but the wrong thing for a model: every slice would
/// load its own copy of the weights and run its own inference. Here the host's
/// threads drive whole renders of different instances, and ONNX Runtime's own
/// thread pool does the intra-frame parallelism (see ModelRunner's thread
/// budget).
class InferencePlugin : public OFX::ImageEffect
{
public:
    explicit InferencePlugin(OfxImageEffectHandle handle);

    void render(const OFX::RenderArguments& args) override;

    // Asks the host for the pixels the window's edge tiles need: the window
    // grown by the halo, clamped to the source region of definition. render()
    // packs exactly that region, so the declaration is what it uses and not a
    // wish.
    void getRegionsOfInterest(const OFX::RegionsOfInterestArguments& args,
                              OFX::RegionOfInterestSetter& rois) override;

    bool getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args,
                               OfxRectD& rod) override;

    bool isIdentity(const OFX::IsIdentityArguments& args,
                    OFX::Clip*& identityClip,
                    double& identityTime) override;

    void changedParam(const OFX::InstanceChangedArgs& args, const std::string& paramName) override;

private:
    /// Loads the session for `path` if it is not the one already loaded.
    /// Throws OFX::Exception on failure, never a bare std::exception.
    /// Returns a shared_ptr so the caller keeps the session alive even if a
    /// later render replaces the cached one.
    std::shared_ptr<ModelRunner> AcquireRunner(const std::string& path, double time);
    std::vector<PresetControl> PresetControls();
    void RefreshVisibility();
    void SavePreset(double time);
    void LoadPreset(double time);

    OFX::Clip* _dstClip;         // borrowed, never deleted
    OFX::Clip* _srcClip;         // borrowed, never deleted
    // Resolved once, when the instance is created: ONNX_MODEL_PATH, else the
    // model.onnx the bundle ships in Contents/Resources. Not a parameter - a host
    // that applies the effect through AddEffect cannot set one.
    std::string _modelPath;
    OFX::IntParam* _tileSize;
    OFX::IntParam* _halo;
    // Read-only label: which execution provider the session got, and why not
    // CUDA when it did not. Written when the session is created.
    OFX::StringParam* _provider;
    // Auto / CUDA / CPU, as the user chose it. This says what was *asked* for;
    // _provider says what the session was actually granted, and the two are
    // different claims (references/onnx-and-tensorrt.md §6).
    OFX::ChoiceParam* _deviceMode;
    // FP32 / TF32, shown only when the device mode may use CUDA; hidden in CPU
    // mode and restored by the preset load path's visibility refresh.
    OFX::ChoiceParam* _precision;
    OFX::StringParam* _presetPath;

    std::mutex _runnerMutex;
    std::shared_ptr<ModelRunner> _runner;
    std::string _loadedPath;
    // The provider and precision request the cached runner was built for:
    // switching either has to rebuild the session, or the label and numbers
    // would describe the old one.
    std::string _loadedProvider;
    std::string _loadedPrecision;
};

class InferencePluginFactory : public OFX::PluginFactoryHelper<InferencePluginFactory>
{
public:
    InferencePluginFactory();

    void describe(OFX::ImageEffectDescriptor& desc) override;
    void describeInContext(OFX::ImageEffectDescriptor& desc, OFX::ContextEnum context) override;
    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle, OFX::ContextEnum context) override;
};

} // namespace aiofx

#endif // AIOFX_PLUGIN_H
