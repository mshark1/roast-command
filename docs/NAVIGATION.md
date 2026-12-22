# Navigation between the pages (#56)

Status: proposal, for agreement before any code. Nothing here changes behavior.

#56 proposed five sections for the whole app. Since then six pages have been built one at a time, so
this note starts from what exists and says what to build first.

## What exists

| Page | Opened from | Links out to |
|---|---|---|
| `index.html` (dashboard) | the address, the overview, the setup page | overview, setup |
| `phone.html` | the overview, or the address | overview, setup |
| `setup.html` | the dashboard, the phone page, the overview | dashboard, overview |
| `cooks.html` (every cook) | the dashboard, the phone page, setup | setup, each cook's dashboard and phone page |
| `debrief.html` (past cooks) | **nothing** | dashboard (back link) |
| `sounds.html` | **nothing** | dashboard |

Settings is a panel on the dashboard and the phone page, not a page.

## What is wrong today

1. **Nothing links to the past cooks page.** `debrief.html` can be reached only by typing its address, so
   the work of #53 and #78 can't be found from the app.
2. **Every page links to a different set of pages.** The setup page has no way to the past cooks, the
   overview reaches a dashboard only through a cook's card, and the sounds page (now in the settings
   panel) is linked from nowhere.
3. **Links lose the cook, and a new tab loses the key.** `withKey` copies only `fixture`, `play` and `speed`.
   The control key lives in `sessionStorage`, so it survives plain links in the same tab, but not a link opened
   in a new tab. What a link really loses is the cook: from `/?cook=A`, `withKey('./')` gives `/`.
4. **With two cooks the page you want depends on which cook you mean,** and only the overview knows.

## Proposal

### 1. Sections to show

#56's five sections, matched to what exists:

| Section | Page | Shown today? |
|---|---|---|
| **Cook** | dashboard on a laptop, `phone.html` on a phone | yes |
| **Cooks** | `cooks.html`, the overview: the active cooks, probes, resume, close | yes, but the dashboard and phone page hide the link with one cook |
| **Start** | `setup.html` | yes |
| **History** | `debrief.html` (named "Past cooks" on the page; to settle) | yes, unlinked |
| **Probes** | probe check, calibration and signal (#47, #114) | no, not built |
| **Record** | ranks and commendations (#35) | no, not built |

**Cooks is always shown,** not only with two cooks: the overview also does resume, close and moving probes.
**Only show sections that exist.** Probes and Record get a link when their page lands, so there are no
dead entries and #47 and #35 don't wait on this.

### 2. One strip, drawn by one file

A new `web/js/nav.js` draws a `<nav>` on each page with the sections above. The current section is marked.
Every link goes through `withKey`. Only the **Cook** link carries the cook (`?cook=<id>`), and only when that id
is one of the active cooks in `/api/overview`: on `debrief.html`, `?cook=` means "open this cook's debrief", so
History must not carry it, and the id of a finished cook sends the dashboard to the overview. **Cook** goes to
`./` on a laptop and `phone.html` on a phone; the strip chooses by the page's width when it loads (600 px or
less is a phone), and the dashboard and phone page link to their own kind.

It stays plain pages and links, with no build step and no single-page app. This answers #56's open
question: links are enough.

### 3. Where it goes

- **Phone (up to 600 px wide):** a bottom bar, on every page, setup, cooks and past cooks included, as #56 proposed, because the phone is used
  one-handed at the oven. Alerts and banners stay above it. It must not cover the plan or the alarm card; the existing
  banner overlay (#87) already starts under the header, so the bar takes the other edge.
- **Laptop and TV dashboard:** the dashboard header is full (see #84, #86), so it gets one **Menu** key
  that opens the list, not a row of five links. Setup, cooks and past cooks pages get the strip along the
  top on a laptop.
- **Opening page:** unchanged. The dashboard and phone page open as they do now (the cook's own page with
  one cook, the overview with two, `docs/SERVER.md`).

### 4. View-only and control

- Whether the page is view-only comes from `can_control` in `/api/overview`, not from having a key, since a
  stored key can be out of date.
- A view-only link on the home network (and today's view URL) shows **Cook**, **Cooks** and **Past cooks**. **Start** and
  anything that changes a cook are left out, rather than shown and then refused. The overview already
  says "View only" and hides its close, resume and move keys without the control key (`cooks.js`), and the
  past cooks page needs the key only for notes. The remote page in #46 stays limited to its one cook: no
  Cooks, no Past cooks.
- With the control key, everything is shown.

### 5. What it costs to build

| Step | Size | Touches |
|---|---|---|
| 1. `nav.js`, the strip on the three non-dashboard pages, and a "Past cooks" link on the dashboard and the phone page | small | new `web/js/nav.js`, `cooks.html`, `setup.html`, `debrief.html`, `index.html`, `phone.html`, their CSS |
| 2. Phone bottom bar | small | `phone.html`, `phone.css` |
| 3. Dashboard Menu key | small | `index.html`, header CSS, `settings.css`: the header width tests in `tests/browser` must keep passing at 1280, 1366 and 1512 px |
| 4. Probes and Record entries | each with its own page | |

**Changed after trying it (#193).** The header strip was replaced by a side menu, drawn in `mockups/nav-rail.html`. It folds to icons (the panel key at its top, or `[`) and remembers that; on a phone it is a bottom bar. It lists **Home** (the overview, `cooks.html`, with the number of running cooks), then the **running cooks**, each with a dot for how it is going and a link straight to that cook, then **Start a cook** (only with the control key), **Past cooks**, and greyed **Record** and **Probes** until those pages exist. Listing the cooks means no link has to guess which cook is meant, which is what made the Cook tab of the first version look dead with two cooks running. This covers step 2 (the phone bar) and replaces step 3 (the dashboard Menu key).

Still to do: Home becomes an overview with the running cooks, the latest results and the latest achievements; the cook pages get chips to switch between cooks; the dashboard and the phone page get the menu (the TV opens on its cook as now, and hides the menu in full screen); and Settings joins the menu, which needs the settings panel on the pages that do not have it yet.

Step 1 alone fixes the unreachable past cooks page, because the dashboard and the phone page get their own
"Past cooks" link (with one cook they hide the overview link, so the strip alone would not reach it). No server change and no `VIEW_STATE.md` change is
needed; the pages already know whether they have the key and which cooks are active (`/api/overview`).

Tests: a browser test per page that every shown link opens a page that loads without errors and keeps
the key; one that a view-only link shows no Start; one that, with two cooks, the strip keeps the cook.

## Where this differs from #56

#56 proposed one strip for the whole app, with five sections, built in one go. This note drops Probes and
Record until their pages exist, keeps the dashboard to a single Menu key, and starts with step 1 alone. What a
view-only link sees, and the opening page, are above.

## Decisions (answered by mshark1 on the PR)

1. **Phone and laptop pages stay separate** for now; only the strip is shared.
2. **The TV dashboard gets one Menu key,** hidden in full screen.
3. **The overview is the cook switcher:** Cook and Cooks stay two sections.
4. **"Past cooks,"** the name the page already uses.
5. **Step 1 goes ahead on its own,** with the extra "Past cooks" link on the dashboard and phone page.

## Not in scope

Visual design (colors, icons, spacing), onboarding and the guided start (#50), and what Probes and Record
contain. They plug into the strip when they exist.

## What was built (#193)

The strip became a **side menu** (`web/js/nav.js`, `web/css/nav.css`) on the dashboard, phone page, Home,
setup and past cooks pages. It folds to icons (`[` key, saved in this browser) and is a bottom bar on a phone.

- **Home** (`cooks.html`) is the overview: the running cooks, then "Kitchen so far" (cooks finished, average
  forecast error, how many finished within 10 minutes) and the latest results, from `/api/cooks`.
- **The running cooks are listed in the menu,** each with a status dot, so the cook you want is one click away
  and the old Cook/Cooks pair is gone. The page you are on is marked.
- **Settings and the sound key sit together at the foot of the menu.** Both are saved per browser, so they
  are global, not part of a cook. The dashboard header keeps only FULL and CONTROL.
- **Full screen hides the menu** (the TV), and the sound key moves up to the header there.
- Record and Probes show greyed as "soon" until their pages exist.
