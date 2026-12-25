# Design tokens

`tokens.json` is the source of truth (W3C Design Tokens format). Two files are generated from it by
`python scripts/build_tokens.py`; a test fails if either is out of date.

| File | For |
|---|---|
| `../css/tokens.css` | the app: `--rc-*` custom properties, night by default, `html[data-theme="day"]` for day |
| `tokens.studio.json` | designers: Tokens Studio sets `core`, `night`, `day` and two themes, Night and Day |

## Two tiers
- **core**: raw values (`color.phosphor.500`, `color.sage.300`). Name says what it is.
- **semantic**: what the app uses (`bg.card`, `text.muted`, `status.warn`, `text.on-accent`). Name says the job.
  Day changes the semantic tier only, in `themes.day`.
- A fill always has its text color beside it (`accent-solid` with `text.on-accent`, `status.crit-solid` with `text.on-crit`).
  `tests/test_tokens.py` checks every pair listed there at 4.5:1 in both themes.

## Hand-off to Figma or Penpot
1. **Tokens Studio for Figma** (plugin): Settings, Add new, choose "File" or "Sync", point it at `tokens.studio.json`.
   Turn on the DTCG option if offered. The Night and Day themes appear in the Themes tab.
2. **Penpot** reads W3C tokens natively (Tokens panel, Import). Import `tokens.json`.
3. **Figma variables**: use Tokens Studio's "Styles & Variables" export from the imported sets (modes: Night, Day).

**Not tested.** These steps come from each tool's documentation. The files have not been imported into Figma or
Penpot yet. Shadow and font-family tokens are the likely rough spots (some importers want them as composite or
string types). If an import breaks, change the generator, not the output file.

## Adding a theme
Add a block under `themes` in `tokens.json` with only the semantic values that change, run the script, and
add the name to `THEMES` in `web/js/theme.js`. The contrast test needs the new name added to its theme list.

## Fonts
B612 Mono and Share Tech Mono, self-hosted in `../fonts/` (SIL OFL 1.1; see its README).
