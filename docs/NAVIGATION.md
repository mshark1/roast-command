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
3. **The control key has to be carried by hand.** Each link calls `withKey(...)`; a page that forgets
   loses the key and the user lands on a read-only view with no explanation.
4. **With two cooks the page you want depends on which cook you mean,** and only the overview knows.

## Proposal

### 1. Sections to show

#56's five sections, matched to what exists:

| Section | Page | Shown today? |
|---|---|---|
| **Cook** | dashboard on a laptop, `phone.html` on a phone | yes |
| **Cooks** | `cooks.html`, the overview: the active cooks, probes, resume, close | yes, only when there are two |
| **Start** | `setup.html` | yes |
| **History** | `debrief.html` (named "Past cooks" on the page; to settle) | yes, unlinked |
| **Probes** | probe check, calibration and signal (#47, #114) | no, not built |
| **Record** | ranks and commendations (#35) | no, not built |

**Only show sections that exist.** Probes and Record get a link when their page lands, so there are no
dead entries and #47 and #35 don't wait on this.

### 2. One strip, drawn by one file

A new `web/js/nav.js` draws a `<nav>` on each page with the sections above. The current section is marked.
Every link goes through `withKey`, and carries the current cook (`?cook=<id>`) when more than one cook is
active, so the key and the cook are handled in one place instead of eleven.

It stays plain pages and links, with no build step and no single-page app. This answers #56's open
question: links are enough.

### 3. Where it goes

- **Phone (up to 600 px wide):** a bottom bar, as #56 proposed, because the phone is used one-handed at
  the oven. Alerts and banners stay above it. It must not cover the plan or the alarm card; the existing
  banner overlay (#87) already starts under the header, so the bar takes the other edge.
- **Laptop and TV dashboard:** the dashboard header is full (see #84, #86), so it gets one **Menu** key
  that opens the list, not a row of five links. Setup, cooks and past cooks pages get the strip along the
  top.
- **Opening page:** unchanged. The dashboard and phone page open as they do now (the cook's own page with
  one cook, the overview with two, `docs/SERVER.md`).

### 4. View-only and control

- A view-only link (#46, and today's view URL) shows **Cook**, **Cooks** and **History**. **Start** and
  anything that changes a cook are left out, rather than shown and then refused. The overview already
  says "View only" and hides its close, resume and move keys without the control key (`cooks.js`), and the
  past cooks page needs the key only for notes.
- With the control key, everything is shown.

### 5. What it costs to build

| Step | Size | Touches |
|---|---|---|
| 1. `nav.js`, the strip on the three non-dashboard pages, and a link to past cooks from the overview and setup | small | new `web/js/nav.js`, `cooks.html`, `setup.html`, `debrief.html`, their CSS |
| 2. Phone bottom bar | small | `phone.html`, `phone.css` |
| 3. Dashboard Menu key | small | `index.html`, header CSS, `settings.css`: the header width tests in `tests/browser` must keep passing at 1280, 1366 and 1512 px |
| 4. Probes and Record entries | each with its own page | |

Step 1 alone fixes the unreachable past cooks page. No server change and no `VIEW_STATE.md` change is
needed; the pages already know whether they have the key and which cooks are active (`/api/overview`).

Tests: a browser test per page that every shown link opens a page that loads without errors and keeps
the key; one that a view-only link shows no Start; one that, with two cooks, the strip keeps the cook.

## Questions

1. **Are phone and laptop pages one responsive set, or two?** This note keeps two (as today) and only
   shares the strip. Merging them is a separate, larger decision.
2. **Is the TV dashboard exempt?** I propose it keeps a single Menu key and otherwise stays a watching
   screen.
3. **Is the overview the cook switcher,** so Cook and Cooks stay two sections, or should Cook open a
   list when there are several?
4. **"History" or "Past cooks"?** The page says Past cooks; #56 says History.
5. **Should step 1 go ahead on its own first,** before 2 and 3 are agreed?

## Not in scope

Visual design (colors, icons, spacing), onboarding and the guided start (#50), and what Probes and Record
contain. They plug into the strip when they exist.
