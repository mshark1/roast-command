# 0001: Cooks, cookers and probes

Status: proposed, partly built (checked 2026-12-26). Several cooks at once, their routes, the overview and probe
assignment are built; of separate cooker records, only saving an oven and naming it in a cook is built (`data/cookers/<id>/cooker.json`, `/api/cookers`). The text below is as written
before that work. Tracks #20; the work it describes is #21 to #24.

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
| Convection, the range it can hold | Target temperatures: low roast and sear |
| Whether it was cold when the food went in | Phase events (in, pull, rest, sear, done) |
| | Which cooker it is in during each phase |

A cook names its cooker per phase, so a roast can come out of the smoker and sear in the oven.
`CookPlan.cookers` holds one cooker id for each phase spent in a cooker (#41). A phase has one
cooker; changing cookers in the middle of a phase is not covered.

**Temperatures.** The sear temperature belongs to the cook, like the low-roast temperature: it
is what this piece of meat wants (`CookPlan.sear_oven_f`, `low_oven_f`). The cooker owns what it
can do (`Cooker.temp_min_f`, `temp_max_f`) and what it actually did (its set-point history).
When a phase names a cooker:

- recommendations stay inside both the plan's range (`oven_min_f` to `oven_max_f`) and the
  cooker's range;
- a sear target above the cooker's maximum is refused when the cook is created, with a message
  naming the cooker and its maximum;
- the cooker's `convection` is used for that phase and `CookPlan.convection` is ignored.

Only phases spent in a cooker can name one: `low_roast`, `sear_preheat` and `sear` today. When
`sear_preheat` names none, it uses the sear's cooker.

A cook that names no cooker uses the plan's values, as today.

`CookEngine(roast, plan)` stays one per cook and does not change. It is handed the cooker's
ambient readings and set-point history as inputs, which is what it reads from the cook today
(see Storage for where they are loaded).

### 2. Addressing

- Cook commands move to `POST /api/cooks/{cook_id}/command`.
- Cooker commands (set point, door) go to `POST /api/cookers/{cooker_id}/command`.
- `POST /api/command` keeps working while exactly one cook is active. With two or more it
  answers 409 and lists the active cook ids. It never guesses.

**Active** means the cook has a session in the `Hub`: it was started or resumed since the server
started, and it has not reached `done`. An unfinished cook on disk is not active. As today,
nothing is resumed on restart unless the person asks (`--resume`, `--ask-resume`, the resume
button), so an old abandoned cook cannot block commands. The overview lists unfinished cooks
separately, as cooks that can be resumed. A cook stops being active when it reaches `done` or
when the person closes it from the overview.

### 3. State

- The per-cook `State` in `docs/VIEW_STATE.md` keeps its shape and gains a `cooker` block. It is
  served at `GET /api/cooks/{cook_id}/state` and on `WS /ws?cook={cook_id}`.
- A new, small `Overview` lists active cooks and cookers with their headline numbers. It is
  served at `GET /api/overview`.
- `GET /api/state` and a bare `/ws`, by number of active cooks:

  | Active cooks | `GET /api/state` | bare `/ws` |
  |---|---|---|
  | None | As today: the state with no cook | As today |
  | One | As today: that cook's state | As today |
  | Two or more | 409 with the active cook ids | One message listing the active cook ids, then the server closes it |

  A page that gets the 409 or the list sends the person to the overview page.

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

- `data/cooks/<id>/` stays as it is. `plan.json` gains `cookers`, a map from phase to cooker id,
  as in #41: `{"low_roast": "smoker", "sear": "kitchen-oven"}`. It is left out when the cook
  names no cooker.
- `data/cookers/<id>/` is new: `cooker.json`, plus `readings.jsonl` (ambient) and
  `events.jsonl` (set point, door).
- Cooks saved before this change load without converting any files. A cook with no `cookers`
  keeps reading its own ambient readings and set-point events.

**Loading.** `CookStore.load(cook_id)` stays the one way to read a cook, and it joins the two
folders. For each phase that names a cooker, it adds that cooker's ambient readings, set points
and door openings for the time the cook spent in the phase, and returns the same four values as
today. Resume, replay, the demo and `backtest --cook` already go through it, so they get the
cooker's data without changes of their own.

The cost: a cook's folder alone no longer holds everything about the cook. Sharing or archiving
one cook needs an export that writes the joined result into a single folder in today's layout.
That export is part of #22.

### 6. Radio

One `rtl_433` process, owned by the `Hub` and not by a session. It routes each reading by the
probe's assignment.

### 7. Stack

Stay on Python and the browser pages. The fit needs numpy and scipy, the pages already work on
any phone on the network, and the radio needs a host PC whatever the UI is. A native app would
only pay off if the engine had to run on the phone or read Bluetooth probes directly. If phone
alerts become the need, an installable web app with notifications is the smaller step.

## Changes to shared contracts

- `roastcmd/models.py`: add `Cooker` (id, name, kind, temperature range, convection) and
  `CookPlan.cookers` (a cooker id per phase). Both are in #41, agreed by the lead. `Reading`,
  `PhaseEvent`, `Roast` and `Prediction` do not change.
- `CONTRACT.md`: list `Cooker`, and describe `CookPlan.cookers` and how `plan.json` stores it.
- `docs/VIEW_STATE.md`: add `plan.cookers`, the `cooker` block, `Overview` and the new paths.

## Alternatives considered

- **Run one server per cook, on different ports.** Works today with no code. Two servers cannot
  share one radio dongle, two roasts in one oven would each log the oven separately, and there
  is no combined view. Fine as a stopgap, not as the design.
- **Keep the oven inside the cook.** No model change, but two cooks in one oven store the same
  ambient readings twice and can disagree about the set point.
- **Copy the cooker's data into each cook as it arrives.** Every cook folder stays complete and
  nothing that reads a cook changes. But undo and late entries would have to be repeated in
  every copy, and a missed one leaves two cooks disagreeing about the same oven. Joining in one
  loader keeps a single copy.
- **One State with every cook inside it.** One subscription for everything, but every page and
  fixture changes at once, and the message grows with each cook.

## Decided in review

Answers from the lead on #37:

1. **Different set points in one cooker.** Show each cook's recommendation and let the person
   choose. Warn when the cooks' oven ranges do not overlap. A joint recommendation can come
   later.
2. **Door openings.** A door opening is a cooker event and counts for every cook in that cooker
   at the time. A roast that is out resting is not affected.
3. **Limit on active cooks.** No hard limit; test with four. Each prediction takes about 50 to
   75 ms.
4. **Control key.** Stays one per server.
5. **Convection.** The cooker's `convection` wins for a phase that names a cooker.
   `CookPlan.convection` stays for cooks that name none.
6. **Which phases can name a cooker.** Any phase spent in a cooker: today `low_roast`,
   `sear_preheat` and `sear`, plus cooker phases added in #23, such as a wrap or a hold.
   `setup`, `rest` and `done` are refused. When `sear_preheat` names no cooker, it uses the
   sear's cooker. The check is part of #22.


## Order of work

1. `Hub` holds several sessions and owns the radio; one-cook behavior is unchanged (#21).
2. Cooker record and storage; cooks point at a cooker (#22).
3. Pages take a cook id; overview page.
4. Profile-defined phases and more cuts build on this (#23, #24).
