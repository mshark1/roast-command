# Vendored third-party code

Everything here is served as-is from disk so the dashboard works offline (no CDN at runtime).

## three.js r187 (npm `three@0.187.0`, MIT, see `three/LICENSE`)

Source: https://cdn.jsdelivr.net/npm/three@0.187.0/ (the npm package files, unmodified except as noted).

| File | Why |
|---|---|
| `three/build/three.module.js`, `three/build/three.core.js` | core (module imports `./three.core.js`) |
| `three/examples/jsm/loaders/GLTFLoader.js` (+ `utils/BufferGeometryUtils.js`, `utils/SkeletonUtils.js`) | load `roast_retro.glb` |
| `three/examples/jsm/postprocessing/{EffectComposer,RenderPass,UnrealBloomPass,OutputPass,ShaderPass,MaskPass,Pass}.js` (+ `shaders/{CopyShader,LuminosityHighPassShader,OutputShader}.js`) | bloom |
| `three/examples/jsm/lines/{LineSegments2,LineMaterial,LineSegmentsGeometry}.js` | fat line-art twine |

**Local change:** in every file under `three/examples/jsm/`, the bare specifier `from 'three'` was
rewritten to the relative path `from '../../../build/three.module.js'`, so no import map is needed
by any page that imports `/roast3d/roast3d.js`. Re-apply with:

```sh
grep -rl "from 'three'" three/examples | xargs sed -i "s#from 'three'#from '../../../build/three.module.js'#"
```

To upgrade: download the same file list for the new version (each addon's relative imports
must come along), re-apply the rewrite, and check `web/roast3d/demo.html`.
