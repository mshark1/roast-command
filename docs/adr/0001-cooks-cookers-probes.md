# 0001: Cooks, cookers and probes

Status: proposed. Nothing here is built yet. Tracks #20; the work it describes is #21 to #24.

## Why

Today the server runs one cook. The `Hub` holds a single `CookSession`, the page state describes
one cook, commands carry no cook id, and each session starts its own radio. The oven is not a
thing of its own: its set point lives in the cook's phase events and its temperature in the
cook's readings.

We want to run several cooks at once: two roasts in one oven, or one in the oven and one in a
smoker outside. That needs three things to be separate: the **cook** (a piece of meat and its
plan), the **cooker** (an oven, smoker or grill) and the **probe** (a sensor that can be moved).

## Proposal

### 1. What belongs to the cooker and what to the cook

| Cooker | Cook |
|---|---|
| Set point and its history | Roast (cut, weight, size, start temperature) |
| Door openings | Pull temperature, dinner time, rest, sear time |
| Ambient probe readings | Meat probe readings |
| Convection, temperature range | Phase events (in, pull, rest, sear, done) |
| Whether it was cold when the food went in | Which cooker it is in during each phase |

A cook names its cooker per phase, so a roast can come out of the smoker and sear in the oven.

`CookEngine(roast, plan)` stays one per cook and does not change. It is handed the cooker's
ambient readings and set-point history as inputs, which is what it reads from the cook today.

### 2. Addressing

- Cook commands move to `POST /api/cooks/{cook_id}/command`.
- Cooker commands (set point, door) go to `POST /api/cookers/{cooker_id}/command`.
- `POST /api/command` keeps working while exactly one cook is active. With two or more it
  answers 409 and lists the active cook ids. It never guesses.

### 3. State

- The per-cook `State` in `docs/VIEW_STATE.md` keeps its shape and gains a `cooker` block. It is
  served at `GET /api/cooks/{cook_id}/state` and on `WS /ws?cook={cook_id}`.
- A new, small `Overview` lists active cooks and cookers with their headline numbers. It is
  served at `GET /api/overview`.
- `GET /api/state` and a bare `/ws` behave as today while one cook is active.

Existing pages keep working for one cook, and each page changes little: it reads a cook id from
its URL. Only the overview page is new.

### 4. Probes

- `data/probes.json` keeps mapping a radio sensor to a stable `probe_id`.
- Each probe is assigned to one cook (meat) or one cooker (ambient). The assignment is stored
  with a start time, so a probe can be moved during a cook without rewriting history.
- Readings from an unassigned probe are kept and shown as unassigned. They are never dropped.
- Manual entries are scoped by the path they are sent to: `m` and `m2` to a cook, `o` to a
  cooker.

### 5. Storage

- `data/cooks/<id>/` stays as it is. `plan.json` gains the cooker id.
- `data/cookers/<id>/` is new: `cooker.json`, plus `readings.jsonl` (ambient) and
  `events.jsonl` (set point, door).
- Cooks saved before this change load without converting any files. A cook with no cooker id
  gets a cooker built in memory from its own ambient readings and set-point events.

### 6. Radio

One `rtl_433` process, owned by the `Hub` and not by a session. It routes each reading by the
probe's assignment.

### 7. Stack

Stay on Python and the browser pages. The fit needs numpy and scipy, the pages already work on
any phone on the network, and the radio needs a host PC whatever the UI is. A native app would
only pay off if the engine had to run on the phone or read Bluetooth probes directly. If phone
alerts become the need, an installable web app with notifications is the smaller step.

## Changes to shared contracts

- `roastcmd/models.py`: add `Cooker` (id, name, kind, temperature range, convection). `Reading`,
  `PhaseEvent`, `Roast` and `Prediction` do not change. Needs the lead's agreement, per
  `CONTRACT.md`.
- `docs/VIEW_STATE.md`: add the `cooker` block, `Overview` and the new paths.

## Alternatives considered

- **Run one server per cook, on different ports.** Works today with no code. Two servers cannot
  share one radio dongle, two roasts in one oven would each log the oven separately, and there
  is no combined view. Fine as a stopgap, not as the design.
- **Keep the oven inside the cook.** No model change, but two cooks in one oven store the same
  ambient readings twice and can disagree about the set point.
- **One State with every cook inside it.** One subscription for everything, but every page and
  fixture changes at once, and the message grows with each cook.

## Open questions

1. Two cooks in one cooker can want different set points. Proposal for a first version: show
   each cook's recommendation and let the person choose. A joint recommendation can come later.
2. Does opening the door for one cook count as a door event for every cook in that cooker?
   Proposal: yes, it is a cooker event.
3. Is there a limit on active cooks? Each prediction takes about 50 to 75 ms, so a handful is
   cheap. Proposal: no hard limit; test with four.
4. Should the control key stay one per server, or become one per cook?

## Order of work

1. `Hub` holds several sessions and owns the radio; one-cook behaviour is unchanged (#21).
2. Cooker record and storage; cooks point at a cooker (#22).
3. Pages take a cook id; overview page.
4. Profile-defined phases and more cuts build on this (#23, #24).
