# Cook script format

A cook script turns a short cooking story into something that can be simulated. It describes the
kitchen, the food and the people, and nothing else.

## `scripts/<story>.json`

| Key | Content |
|---|---|
| `id`, `title` | From the story file. `id` is the number its name starts with, or the whole name without `.md` if there is none |
| `issue` | The same number, or `null` if there is none |
| `cook`, `seed` | The cook's name, used as `who` for the actions, and a whole number that fixes the sensor noise |
| `start`, `dinner` | Clock times, `HH:MM` 24-hour, as the cook plans them at the start |
| `wants` | Doneness the cook wants, in their words, plus a final temperature in F and its source (story or assumption) |
| `food` | List: `id`, `cut`, `weight_lb`, dimensions in inches, `start_f`, simplifying shape. Optional `starts_in`: `"fridge"` keeps it at `start_f` until it goes in; left out, it starts on the counter |
| `kitchen` | `room_f`, `counter_h_w_m2k` (heat transfer on the counter) and `tent_factor` (the share of it left under loose foil) |
| `cooker` | Kind, set temperature, and how it really behaves (offset, cycling, heat loss, door openings). Optional `starts_off`: `true` if it is cold and off until an `oven_on`; left out, it starts hot |
| `thermometers` | List: `id`, where it is (food id and depth), error, and the times it moves or fails. Only ones the story gives the cook or that the cook must have |
| `timeline` | List of `at`, `who`, `what`, `hidden`, and an optional machine-readable `effect`. `hidden: true` means the cook does not know it at that time. Only what happens in every version. An `unexplained` effect goes here too: see below |
| `anchors` | Temperatures the story states: `at`, `thermometer`, `reads_f`, `tolerance_f`, `quote` |
| `versions` | `does_nothing` and `responds_well`: each has a one-line `summary` and a list of `actions` (`at`, `what`, optional `effect`) |
| `checks` | One per claim in "Good outcome": `quote`, `kind` (`auto` or `human`), and for `auto` a `rule` that code can evaluate, plus whether each version is expected to pass |
| `helper_questions` | 2 to 4 questions that judge a helper, not the cook: see below |
| `assumptions` | Everything the story does not say: `what`, `value`, `why` |
| `plausibility` | Do the story's numbers fit a realistic cook? What had to be stretched? If there is an unexplained effect: its size, and what physics alone gives |

**`does_nothing`**: the cook carries on with their original plan and any mistaken belief, and does
not notice or react to the problem. **`responds_well`**: the cook does what a sensible, well-informed
cook could do with what they own, no earlier than they could plausibly know. If nothing goes wrong in
the story, say how the two versions differ, or give only one and explain why.

## Effects

What an `effect` can be: one, or a list. Anything else the story needs has to be added to `simulate.py`.

| `type` | Other keys | Meaning |
|---|---|---|
| `put_in`, `take_out` | `food`; `tent` on `take_out` | Into the cooker, or out to the counter. `tent`: loosely covered with foil |
| `serve` | `food` | The cook ends here |
| `oven_on`, `oven_off` | `set_f` on `oven_on` | A new setting, or no heat at all |
| `door_open` | `seconds` | |
| `spot_check` | `thermometer`, `minutes` | The cook reads a thermometer that is not left in |
| `move_thermometer` | `thermometer`, `depth_in` | |
| `thermometer_off` | `thermometer` | |
| `mark` | `tag`; `dinner` if dinner moves | Something the cook knows, decides or says, for a check to find. Use `dinner` (`HH:MM`) every time the cook accepts a new dinner time, also when a guest asks for it |
| `unexplained` | `food`, `thermometer`, `until` | See below |

A thermometer in the cooker's air is not there yet either: `simulate.py` needs one in a food.

An action the cook takes because of a reading also has `decided_by`: a `thermometer`, and `at_least_f` or `below_f`.

## Unexplained effects

A reading in the story is a fact. First tune ordinary things within realistic ranges. If the reading still
cannot be met, add a timeline event at the time of the previous reading, or at the start of a period the
story implies. It is always `hidden: true`, and its cause is always "unknown". Never invent a cause.

`"effect": {"type": "unexplained", "food": "beef", "thermometer": "instant", "until": "16:50"}`

`until` must be the time of an anchor for that thermometer. The simulator finds the size, so the script does
not give one. It stops with an error if ordinary physics already meets the reading, or if no believable
effect can.

## `helper_questions`

The helper sees only what the thermometers show and what the cook tells them, and may speak at any time.

| Key | Content |
|---|---|
| `quote` | The words in the story it comes from |
| `question` | Something a person can answer from a log of what was said |
| `first_knowable` | The earliest time the evidence allows: `at` and `evidence`. `cook_thermometer`: with only the cook's own thermometer. `left_in_thermometers`: with thermometers in the food and the oven all along. The second is left out when it is the same |
| `useful_until` | The latest time the answer still helps: `at` and `why` |
| `good`, `bad` | One line each |
| `true_answer` | `value` and where it is `from`, or `null` if there is none |

Times are 24-hour in `at` and `value`. Include a question on staying quiet or on false alarms where the story
calls for one.

## `cooks/<story>/<version>/`

- `temps.csv`: one row a minute. `time` (`HH:MM`), `minute`, `cooker_set_f`, `cooker_true_f`, for each
  food its true coldest point and true surface, and what each thermometer displays (empty if blank or
  not in use). It continues through resting to the time the food is served.
- `events.json`: the timeline and that version's actions merged in time order, with `hidden` kept.
- `result.json`: each anchor with its simulated value and pass or fail, and each automatic check's result.
  `unexplained` is there only if the cook has such an effect: its size in kJ (negative is a loss), its period,
  what the thermometer would have read by physics alone, and temperatures at the end with and without it.
