// 3D looks: the model files for each `visual` named in roastcmd/profiles.py (options for createRoastViewer).
// To add a look, add an entry here; the model conventions are in assets/ROAST_MODEL.md.
const LOOKS = {
  rib_roast: { glbUrl: '/assets/roast_retro.glb', crossSectionUrl: '/assets/roast_retro_cross_section.json' },
};
// Always the same object for the same look, so callers can compare with ===. Unknown names get the rib roast.
export const lookFor = name => LOOKS[name] || LOOKS.rib_roast;
