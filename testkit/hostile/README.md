# testkit/hostile - three wrong-by-design plug-ins

These are host test fixtures, not template material. They live in one bundle,
`Hostile.ofx.bundle`, and each one deliberately breaks a different assumption a
host is not allowed to make. A host that survives all three is behaving on those
three points; a host that does not fails with a frame or a crash the plug-in
caused on purpose.

| Plug-in id | What it does wrong on purpose | What a correct host must do |
|---|---|---|
| `com.ofxplugindeveloper.hostile.identitylefthalf` | `isIdentity` is true only when the whole render window is left of the frame midpoint; `render` copies the left half and inverts RGB in the right half | Ask `isIdentity` for the window it is about to skip, not once for the whole frame; a full or right window answers `kOfxStatReplyDefault` and must be rendered. A host that reuses a true left-window answer for a right or full window silently skips the inversion. |
| `com.ofxplugindeveloper.hostile.garbageoutside` | Fills the whole destination bounds with opaque magenta, then writes the source only inside `renderWindow` | Read only the pixels inside the render window it asked for. The requested window is the source; every pixel outside it, inside the destination bounds, is magenta (`1, 0, 1, 1`). Copying or comparing the whole destination frame without masking sees magenta. |
| `com.ofxplugindeveloper.hostile.infinitroi` | Answers `GetRegionsOfInterest` with `kOfxFlagInfiniteMin`/`kOfxFlagInfiniteMax` on every side | Clip the infinite sentinel rectangle to the source region of definition before allocating or cropping the source image, and render the source copy. A host that feeds the sentinel to arithmetic, allocation or a crop without clamping hangs, allocates wildly or fails. |

## Build and run

```sh
# build the bundle (needs an OpenFX checkout; .ofx-ref is the default)
cmake -S testkit/hostile -B testkit/hostile/build -DOFX_SOURCE_DIR=.ofx-ref
cmake --build testkit/hostile/build --config Release

# build and run the fake-host checks (Linux bundle path)
testkit/build-contract-test.sh /tmp/hostile_test .ofx-ref/include hostile/hostile_test.cpp
/tmp/hostile_test testkit/hostile/build/bundle/Hostile.ofx.bundle/Contents/Linux-x86-64/Hostile.ofx
```

On Windows the bundle is
`testkit\hostile\build\bundle\Hostile.ofx.bundle\Contents\Win64\Hostile.ofx`;
build the test with `testkit\build-contract-test.bat` and pass
`hostile/hostile_test.cpp` as the main source.

`hostile_test.cpp` verifies that each plug-in really is wrong in the stated way:
the identity answer flips at the midpoint and the right half renders inverted, the
garbage plug-in leaves magenta outside a smaller window, and the infinite-RoI
plug-in returns the sentinel declaration. The host-side clipping of the sentinel
is the responsibility of the host under test; `openfx-runner`'s
`crop_inputs_to_roi: true` path clamps it through `Image::crop` and is the
third-party check for that row.
