# Navigation between the pages (#56)

Status: built in #193 (steps 1 and 2 of #56). Record (#35, slice 1), Notifications (#203), Probes (#114) and the FAQ (#284) are pages.

#56 proposed five sections for the whole app. Six pages had been built one at a time by then, so this
started from what existed. It began as a strip across the top of three pages and became a **side menu on
every page**, after trying the strip by hand: with two cooks running, a "Cook" link could not tell which cook
you meant, and the dashboard lost its way around.

## The pages

| Page | What it is | In the menu |
|---|---|---|
| `cooks.html` | **Home**: the running cooks, probe health, "Kitchen so far" figures and the latest results | Home |
| `index.html?cook=<id>` | The cook's dashboard (laptop and TV) | the cook's entry under "Running now" |
| `phone.html?cook=<id>` | The cook's phone page | none; opened from the cook's card on Home (its Phone button) |
| `setup.html` | Start or resume a cook | Start a cook (control link only) |
| `debrief.html` | Past cooks and each cook's debrief | Past cooks |
| `record.html` | **Record**: rank, trophies and totals | Record |
| `notifications.html` | **Notifications**: the alerts kept for each cook | Notifications |
| `probes.html` | **Probes**: what the radio hears | Probes (not on a phone) |
| `settings.html` | **Settings**: every option of this browser (look, comfort, sound, alerts, sound set, units, Record, display, phone) | the cog at the foot of the menu, then "Settings page" in the popup |
| `faq.html` | **FAQ**: short answers about measuring, probes and the forecast, each with its own link (`faq.html#weight`) | FAQ (not on a phone) |
| `sounds.html` | Linked from nowhere; sound sets are chosen in Settings | none, and it does not draw the menu |
| `styleguide.html` | The style guide (`docs/DESIGN_SYSTEM.md`), linked from nowhere | none, and it does not draw the menu |

Settings is both: the cog opens a popup for a quick change (sound, the alert levels, the look), and the popup links to
the full page, `settings.html`. Both are drawn by `fillSettings` in `web/js/settings.js`, so they cannot differ. It is
saved per browser, so it belongs to the menu and not to a cook. On the page itself the cog just scrolls to the top.

## The menu (`web/js/nav.js`, `web/css/nav.css`)

One file draws it, so no page links to a different set of pages. A mock-up is in `mockups/nav-rail.html`.

- **Home**, with the number of running cooks, then **Running now**: each running cook with a dot for how it
  is going (on track, ahead or behind, also said in words for a screen reader) and a link straight to that
  cook's dashboard. On a phone the running cooks are not on the bottom bar; they are cards on Home. Listing the cooks removes the guess about which cook a link means.
- **Start a cook**, drawn only after the overview says `can_control`, so a view-only link is never offered a
  page that would refuse it. **Past cooks**.
- **Record**: rank and trophies.
- **Notifications**: every kept alert, newest first, info hidden unless asked (`docs/VIEW_STATE.md` "Alerts").
- **Probes** (#114): what the radio hears, health of each transmitter, our probes and the cooks that hold them, and the supported models. Read-only. Home carries a one-line health card that links here. On a phone (600 px or less) it is not on the bottom bar, since more than six labels do not fit at 360 px; the Home card is the way in (it is hidden when no radio is configured, so a phone with no radio has no link, and the page would only say there is no radio).
- **FAQ** (#284): short answers in plain language, grouped by topic. Each question is a `<details>` with an `id`, so a link such as `faq.html#weight` opens it; the setup page's weight box links to that one in a new tab (so the typed form is kept), and Home has a small link at the foot because the phone menu does not show it. The text is in the page, so it works offline. Like Probes, it is not on the phone bottom bar.
- **Settings** (the cog) at the foot, in every page. On the cook pages the sound key is not in the menu:
  sound is switched in the Settings popup, which also has a Full screen button (not on a phone). The key shows in
  the page's header only while the browser blocks sound, until the first tap.
- **Alerts:** a cook with an alarm or warning this browser has not seen shows a "!" in a ring, and Home shows
  one too. The server gives each cook in `GET /api/overview` an `attention` field (newest alarm or warning,
  dropped after 10 minutes); opening the cook counts as seeing it, kept in this browser.
- **The page you are on is marked,** and clicking it only scrolls to the top. Other links go through `withKey`, which
  carries `fixture`, `play` and `speed`; the control key lives in `sessionStorage`.
- It **folds to icons** with the panel key at its top or the `[` key (ignored while typing in a field), and
  remembers that in `localStorage`. Under 900 px it starts folded. On a phone (600 px or less) it is a bottom
  bar: Home, Start a cook, Past cooks, Record, Notifications, Settings (Probes and FAQ are left off: eight labels do not fit at 360 px).
- **Full screen hides it** (the TV), and the sound key shows in the header there, since Settings is out of
  reach.
- It follows the server: the overview is polled every 10 s, and a failed poll keeps what was drawn.

### Not jumping between pages

Each link is a normal page load, so the menu is made to sit still: a script in the head
(`web/js/rail-boot.js`) puts the menu's width on the page before the first paint, the column is painted from
the first frame, the menu is drawn from the last overview this browser saw and then corrected, and its width
animates only when a person folds it.

### Short screens

Rows shrink from 44 to 32 px with the screen's height, so the menu scrolls only when it cannot fit.

## What a view-only link sees

The same menu without Start a cook. With one cook running, the dashboard has no header link to anything, so
the menu is how a view-only visitor reaches Home and Past cooks. The control drawer on the dashboard no
longer carries the only link to Past cooks.

With two cooks, going from a cook's page to Past cooks and then to a cook's entry opens that cook; Home is the
overview.

## Decisions (answered by mshark1 on the PR)

1. **Phone and laptop pages stay separate** for now; only the menu is shared.
2. **The overview is the cook switcher:** the running cooks are listed in the menu, so chips on each page are
   not needed.
3. **"Past cooks,"** the name the page already uses.
4. **The menu is on every page** (except the unlinked `sounds.html` and `styleguide.html`), and hidden only in full screen.

## Not built

- Probes page: read-only first slice (#114). Battery level, once a BLE probe reports one, and editing come later.
- A count or dot on the Notifications entry for unread alerts. Only that an alert happened is kept, not whether it was seen.
- Achievements on Home (#35) and the logbook inside Past cooks (#66).
- Visual design beyond the menu itself, onboarding and the guided start (#50).
