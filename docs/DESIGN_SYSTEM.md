# Design system

The look of every page comes from one token file. Change a value there, run one
command, and every page follows. A designer can take the same file into Figma, Penpot or Tokens Studio.

## Where things are

| What | Where |
|---|---|
| The tokens (the one place to edit) | `web/tokens/tokens.json`, W3C Design Tokens format |
| The CSS the pages use | `web/css/tokens.css`, generated; do not edit by hand |
| The file for Tokens Studio, Penpot and Figma | `web/tokens/tokens.studio.json`, generated |
| Shared effects (scanlines, brackets, tags) | `web/css/look.css` |
| Icons (interface icons and cuts) | `web/js/icons.js` (the one place to edit), `web/css/icons.css` |
| App icon and favicon | `web/icons/` |
| Fonts (B612 Mono, Share Tech Mono, both OFL 1.1) | `web/fonts/` |
| The live style guide | `/styleguide.html` on a running server |
| How to hand the tokens to a designer | `web/tokens/README.md` |

After editing `tokens.json`, run `python scripts/build_tokens.py`. `python scripts/build_tokens.py --check` exits 1 when
the generated files are out of date, and `tests/test_tokens.py` makes the same check.

## Two tiers

* **Core** tokens are raw values: the phosphor greens, the sage grays, the red, the amber. Pages never use them.
* **Semantic** tokens say what a value is for: `bg.page`, `text.secondary`, `status.crit`, `tint.warn`. Pages use only these,
  as `--rc-*` custom properties. A theme changes the semantic tokens (`themes.day` in the file). Day and High contrast
  also change the `fx` tokens, for the glow and the overlay.

The old names (`--bg`, `--panel`, `--ink`, `--p1`, `--warn` and so on) are still defined as aliases of the new ones, so
older CSS keeps working. New CSS should use the `--rc-*` names.

## Night, Day and High contrast

`<html data-theme="day">`, `"contrast"` or `"mission"` switches the palette (Night is the default and has no attribute).
`<html data-fx="off">` turns off scanlines and glow, and `<html data-motion="reduce">` turns off every animation and
transition. Settings has a Look section (match this device, Night, Day, High contrast, Mission Ops, and a Scanlines and glow
checkbox) and a Comfort section (Reduce motion). Match this device picks Day when the device asks for a light screen
and High contrast when it asks for more contrast. The choices are saved in this browser (`rc-theme`, `rc-fx`,
`rc-motion`). `js/theme-boot.js` applies them before the page paints, so there is no flash. The 3D roast keeps its own
colors in every theme and follows Reduce motion.

The Settings page (`settings.html`) shows a sample of each theme's colors. A sample is any element with
`data-preview="night|day|contrast|mission"`: `css/tokens.css` defines every semantic token again under that attribute, so a
theme can be shown inside a page that is in another theme. A new theme gets its sample from the same generator.

Night, Day and High contrast are never locked. A theme changes colors only: alarm and warning words, shapes and
meanings are the same in every theme. Mission Ops (cyan on blue-black) is the first unlockable theme (#258): the Record unlocks it
at the rank of Senior Cook (8 counted cooks). The live server saves the unlock the first time it is earned, so it never locks again (a demo
or replay server saves nothing), and Settings shows it locked, with how to earn it, until then. Settings never changes a look you have already saved. Text size is left to the browser zoom,
because the dashboard is laid out to fit the screen.

A color is never the only signal: alarm states keep their words and icons in every theme.

## Contrast

`tests/test_tokens.py` checks the token pairs the pages draw text with, in every theme, against WCAG AA 4.5:1. The style
guide shows the same table with the measured ratios. A new pair goes in `TEXT_PAIRS` in that test. Pairs only exist on
screen in some states (an alarm, a battery-change question, a tooltip), so `test_alarm_and_status_text_is_readable_in_every_theme`
in `tests/browser/test_pages.py` puts the real markup for each state in the page and measures the text against what is
behind it, in every theme. axe-core also runs clean on every page in Night and Day (run by hand, not part of CI).

## Icons

`icon('home')` and `cut('prime_rib')` in `web/js/icons.js` return the SVG as text, or nothing for a name that is not there; the page also needs `css/icons.css`. The
style guide shows all of them. The cuts are named by the cut ids in `roastcmd/profiles.py`.

* 24 x 24 grid, 2 px lines, square ends, 45 degree cut corners. Show icons at 24 or 48 px, where the lines stay sharp, and
  cuts at 72 px or more.
* One color, `currentColor`, so an icon follows the theme. Only the app icon and favicon have fixed colors.
* Each state has its own shape, because a color is never the only signal.
* Icons are hidden from screen readers. Put the word next to an icon, or an `aria-label` on a button that has only an icon.

To add an icon, add its paths to `ICONS`; there is no build step. The PNG and ICO files in `web/icons/` are pictures of the SVG
files beside them, so make them again if an SVG changes.
The SVG files there cannot read the tokens, so their colors are typed in. When a color token they use changes, `tests/test_icons.py`
fails: put the new value in the SVG files, then make the PNG and ICO files again. No test checks the PNG and ICO files.
Every cut except the tri-tip is traced from a FLUX.2 klein 4B drawing (Apache 2.0 weights); the prime rib is also in the app
icon. The rest is drawn by hand.

## Relation to Material 3

The system has the same shape as Material 3: two tiers, surface steps, and a color paired with the "on" color that
sits on it. It keeps its own names, because the look is its own. For a designer working in M3, the roles line up like this:

| Roast Command token | Material 3 role |
|---|---|
| `bg.page` | surface |
| `bg.card` | surface-container |
| `bg.raised` | surface-container-high |
| `line` | outline-variant |
| `text.primary` | on-surface |
| `text.secondary`, `text.muted` | on-surface-variant |
| `accent`, `accent-solid` | primary |
| `text.on-accent` | on-primary |
| `status.crit`, `status.crit-solid` | error |
| `text.on-crit` | on-error |
| `tint.crit` | error-container |
| `status.warn`, `status.info` | no M3 role; kept as status colors |

## Adding a theme

Add a block under `themes` in `tokens.json` that overrides semantic tokens only (and `fx`, if the glow or overlay changes), then run the build. The contrast test
runs on it with no change, because it reads the theme names from the file. To make it unlockable, add it to `UNLOCKABLE` in
`js/theme.js` and to `THEME_UNLOCKS` in `roastcmd/awards.py`, and to the allowed looks in `js/theme-boot.js`. A theme that is in
`UNLOCKABLE` but not in `THEME_UNLOCKS` is listed but stays locked. A theme that is never locked goes in `THEMES` and `LOOKS` in
`js/theme.js` instead, and in `js/theme-boot.js`. Also add the name to the theme list in `web/styleguide.html` and to the theme lists
in `tests/browser/test_pages.py`, which are typed in.

## Not covered yet

* The menu, alerts, probe states and page headers still draw their own icons; they do not use `icons.js` yet.
* Some drawing code in `web/js` (charts, the 3D roast) still has its own colors.
* The Figma, Penpot and Tokens Studio import has not been tried with the real tools; the steps are in `web/tokens/README.md`.
* Checked in Chromium only, not on a real phone, Safari, Firefox or a TV.
