# Writing a cooking story

Short stories about people cooking a roast and what happens to their plan. They are for designing and testing Roast Command, but they never mention it: each one describes a person, a meal and a problem, so it stays valid however the app changes.

All the people and cooks are invented. Times and temperatures are plausible estimates, not logged data: do not use them to check prediction accuracy.

Each story is one file in `stories/`, listed in the table in [README.md](README.md). To turn one into a simulated cook, see
[PROCESS.md](PROCESS.md).

Once a story has a script in `scripts/`, do not change it: the cook was built from its exact words. Write a new story instead.

## The steps

**1. Look for a gap.** Read the titles and themes of the existing stories in `stories/`. Pick a mix of skill, complexity, food and problem that is missing. The same problem with a new name and a different roast is not a new scenario.

**2. Write the story.** Use the present tense and plain language, usually 80 to 250 words. Include:

- who is cooking, how experienced they are, and who they are feeding
- what they are cooking: cut, weight, cooker, and how they want it done
- the clock time at the start, and when they want to eat
- what happens, with a clock time and any temperature the cook can see
- what the cook wants or worries about at that point

**3. Tell only what the cook knows.** If a thermometer has slipped, the story says what it reads, not that it is wrong. Put the real cause under "Behind the scenes".

**4. Do not suggest the solution.** Never mention an app, a screen, an alert or a feature. Ordinary things the cook owns, such as a thermometer, a phone or a kitchen timer, are fine.

**5. Write the good outcome.** One to three sentences on what is true for the cook at the end, not on how they got there. Someone else should be able to read it and judge whether it happened. If the original plan can no longer work, say so: the best honest result is still a good outcome.

**6. Check that it could happen.**

- Work out the timeline. Are the weight, cooking temperature, start time and readings consistent?
- Check safe temperatures against the [USDA chart](https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/food-safety-basics/safe-temperature-chart): 165°F for poultry, and 145°F plus a 3 minute rest for whole cuts of beef, pork and lamb. Many people choose to eat beef and lamb below that, and a story can say so. A good outcome never relies on unsafe pork or poultry, or on unsafe food for someone at higher risk, such as a pregnant guest.
- Use invented people only.

## Fields

| Field | Values |
|---|---|
| Skill | `first-timer`: has not cooked this kind of meal. `occasional`: a few times a year, follows a recipe. `confident`: cooks often and can adapt. `expert`: professional or serious hobbyist. Describe the person doing the cooking when things go wrong. |
| Complexity | From the number of events. `simple`: 0 or 1. `moderate`: 2 or 3. `complex`: 4 or more. |
| Events | How many events there are |
| Food | Cut or cuts |
| Cooker | Such as oven, smoker or grill |
| Themes | A few short tags. Reuse existing ones where they fit. |

An **event** is something that happens after the cooking plan is made and changes the plan or what the cook believes: a text, a surprising reading, a power cut. Facts known from the start, such as having only one oven, are not events.

In a scenario with several events, make them affect each other. A second event is worth adding when it makes the answer to the first one wrong or harder.

## Template

Name the file `stories/a-few-words.md`, in lower case with hyphens and no number. Add a row for it to the table in
[README.md](README.md), with the fields copied exactly and the status "Not started". A test checks both.

```markdown
# Scenario: A few words

- **Skill:** first-timer | occasional | confident | expert
- **Complexity:** simple | moderate | complex
- **Events:** 1
- **Food:** cut or cuts
- **Cooker:** oven
- **Themes:** tag, tag

## Story

[Name] is cooking [weight and cut] for [who], to eat at [time]. It is now [time]. [How they want it done, how experienced they are, and anything that limits them.]

At [time], [what happens, and what the cook can see]. [What they want or worry about.]

[More events, each with a time.]

## Good outcome

[What is true for the cook at the end.]

## Behind the scenes

[Optional: delete this section if it is not needed. What is really happening that the cook does not know.]
```

## Asking an agent for more

Paste this and change the number and the focus:

> Read `scenarios/WRITING.md` and the stories in `scenarios/stories/`. Write 5 new stories that follow the guide and template. Focus on [for example: expert cooks, or poultry, or 4+ events]. Do not read the app's code, its docs, or anything else in `scenarios/`: the stories must not be shaped by what the app can do. Check each story against the guide, and add one file each to `scenarios/stories/`. Only when all the stories are finished, open `scenarios/README.md` and add a row each to the table at the end, with the last column empty. Do not change existing stories. Run `py -3.14 -m pytest -q tests/test_scenarios.py` and open one PR. Report the titles, the gap each one fills, and anything you were unsure is realistic.

When several agents work at once, give each a different focus so they do not write the same story.
