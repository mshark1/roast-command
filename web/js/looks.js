// 3D looks: the model files for each `visual` named in roastcmd/profiles.py (options for createRoastViewer).
// To add a look, add an entry here; the model conventions are in assets/ROAST_MODEL.md.
const PORK_STOPS = [{ f: 35, color: '#05054d' }, { f: 58, color: '#0040ff' }, { f: 88, color: '#00f0ff' }, { f: 116, color: '#1aff40' },
  { f: 140, color: '#fff200' }, { f: 158, color: '#ff7300' }, { f: 188, color: '#ff0d0d' }];
const LOOKS = {
  rib_roast: { glbUrl: '/assets/roast_retro.glb', crossSectionUrl: '/assets/roast_retro_cross_section.json' },
  top_loin: { glbUrl: '/assets/top_loin.glb', crossSectionUrl: '/assets/top_loin_cross_section.json' },
  tri_tip: { glbUrl: '/assets/tri_tip.glb', crossSectionUrl: '/assets/tri_tip_cross_section.json' },
  // stops: pork is pulled at 140 (yellow)
  pork_rack: {
    glbUrl: '/assets/pork_rack.glb', crossSectionUrl: '/assets/pork_rack_cross_section.json', stops: PORK_STOPS,
  },
  pork_loin: {
    glbUrl: '/assets/pork_loin.glb', crossSectionUrl: '/assets/pork_loin_cross_section.json', stops: PORK_STOPS,
  },
  // stops: poultry is pulled at 160 and up, where the beef scale is already solid red
  chicken: {
    glbUrl: '/assets/chicken.glb', crossSectionUrl: '/assets/chicken_cross_section.json',
    stops: [{ f: 35, color: '#05054d' }, { f: 60, color: '#0040ff' }, { f: 95, color: '#00f0ff' }, { f: 130, color: '#1aff40' },
      { f: 160, color: '#fff200' }, { f: 180, color: '#ff7300' }, { f: 215, color: '#ff0d0d' }],
  },
};
// Always the same object for the same look, so callers can compare with ===. Unknown names get the rib roast.
export const lookFor = name => LOOKS[name] || LOOKS.rib_roast;
