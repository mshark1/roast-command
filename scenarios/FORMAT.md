# Cook script format

A cook script turns a short cooking story into something that can be simulated. It describes the
kitchen, the food and the people, and nothing else.

## `scripts/<story>.json`

| Key | Content |
|---|---|
| `id`, `issue`, `title` | From the story file |
| `start`, `dinner` | Clock times, `HH:MM` 24-hour, as the cook plans them at the start |
| `wants` | Doneness the cook wants, in their words, plus a final temperature in F and its source (story or assumption) |
| `food` | List: `id`, `cut`, `weight_lb`, dimensions in inches, `start_f`, simplifying shape |
| `cooker` | Kind, set temperature, and how it really behaves (offset, cycling, heat loss, door openings) |
| `thermometers` | List: `id`, where it is (food id and depth, or air), error, and the times it moves or fails. Only ones the story gives the cook or that the cook must have |
| `timeline` | List of `at`, `who`, `what`, `hidden`, and an optional machine-readable `effect`. `hidden: true` means the cook does not know it at that time. Only what happens in every version |
| `anchors` | Temperatures the story states: `at`, `thermometer`, `reads_f`, `tolerance_f`, `quote` |
| `versions` | `does_nothing` and `responds_well`: each has a one-line `summary` and a list of `actions` (`at`, `what`, optional `effect`) |
| `checks` | One per claim in "Good outcome": `quote`, `kind` (`auto` or `human`), and for `auto` a `rule` that code can evaluate, plus whether each version is expected to pass |
| `assumptions` | Everything the story does not say: `what`, `value`, `why` |
| `plausibility` | Do the story's numbers fit a realistic cook? What had to be stretched? |

**`does_nothing`**: the cook carries on with their original plan and any mistaken belief, and does
not notice or react to the problem. **`responds_well`**: the cook does what a sensible, well-informed
cook could do with what they own, no earlier than they could plausibly know. If nothing goes wrong in
the story, say how the two versions differ, or give only one and explain why.

## `cooks/<story>/<version>/`

- `temps.csv`: one row a minute. `time` (`HH:MM`), `minute`, `cooker_set_f`, `cooker_true_f`, for each
  food its true coldest point and true surface, and what each thermometer displays (empty if blank or
  not in use). It continues through resting to the time the food is served.
- `events.json`: the timeline and that version's actions merged in time order, with `hidden` kept.
- `result.json`: each anchor with its simulated value and pass or fail, and each automatic check's result.
