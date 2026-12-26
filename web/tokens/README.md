# Design tokens

`tokens.json` is the source of truth (W3C Design Tokens format). Two files are generated from it by
`python scripts/build_tokens.py`; a test fails if either is out of date.

| File | For |
|---|---|
| `../css/tokens.css` | the app: `--rc-*` custom properties, night by default, `:root[data-theme="day"]`, `"contrast"` and `"mission"` for the other themes |
| `tokens.studio.json` | designers: Tokens Studio sets `core`, `night`, `day` and two themes, Night and Day (High contrast and Mission Ops are not exported) |

## Two tiers
- **core**: raw values (`color.phosphor.500`, `color.sage.300`). Name says what it is.
- **semantic**: what the app uses (`bg.card`, `text.muted`, `status.warn`, `text.on-accent`). Name says the job.
  A theme changes the semantic tier, in `themes.<name>`; Day and High contrast also change the `fx` tokens (glow and overlay).
- A fill always has its text color beside it (`accent-solid` with `text.on-accent`, `status.crit-solid` with `text.on-crit`).
  `tests/test_tokens.py` checks every pair listed there at 4.5:1 in every theme.

## Hand-off to Figma or Penpot
1. **Tokens Studio for Figma** (plugin): Settings, Add new, choose "File" or "Sync", point it at `tokens.studio.json`.
   Turn on the DTCG option if offered. The Night and Day themes appear in the Themes tab.
2. **Penpot** reads W3C tokens natively (Tokens panel, Import). Import `tokens.json`.
3. **Figma variables**: use Tokens Studio's "Styles & Variables" export from the imported sets (modes: Night, Day).

**Not tested.** These steps come from each tool's documentation. The files have not been imported into Figma or
Penpot yet. Shadow and font-family tokens are the likely rough spots (some importers want them as composite or
string types). If an import breaks, change the generator, not the output file.

## Adding a theme
Add a block under `themes` in `tokens.json` with only the semantic values that change and run the script. The
contrast test picks it up from the file. To offer it in Settings, follow "Adding a theme" in `docs/DESIGN_SYSTEM.md`.

## Fonts
B612 Mono and Share Tech Mono, self-hosted in `../fonts/` (SIL OFL 1.1; see its README).
