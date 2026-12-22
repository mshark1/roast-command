# How to test the app with a cooking story

For the person or agent who runs a story from `stories/`. To write a new story, see [WRITING.md](WRITING.md). This takes a
story, makes a simulated cook from it without looking at the app, plays the cook through the app, and judges what the app
said. #176 "Lights out" is the worked example.

Commands are for Windows and Git Bash, from the repo root of your own worktree.

## The rules

1. **The app stays out of the cook.** The script, the temperatures and the questions come from the story and ordinary
   physics. An agent in a clean folder writes them. It is not given this repo, the app, or an earlier app result, and is told not
   to look for them. That is an instruction, not a lock, so step 3 checks it.
2. **The story is right.** Never change a story, or drop a reading, because physics disagrees. The surprise may have a
   cause nobody noticed, and what matters is how the app does from there. The simulator adds an `unexplained` effect.
3. **Freeze before you look.** Commit the cook before the app runs on it. Afterwards, change it only for a mistake
   against the story, say so in the PR, and do it through a clean-folder agent.
4. **Judge with the questions from the story,** not with what the app happens to do well.
5. **A bad result is a result.** If the app cannot run the story, or handles it badly, write that down. Do not fix the
   app in the same PR.

## Steps

**1. Prepare.** Branch from an up-to-date `master`, then:

```
py -3.14 scenarios/prepare.py new 163 172
```

It makes a folder outside the repo with the stories you name, the finished ones as examples, the format, the brief and the
simulator, checks that nothing in it mentions the app, and prints the commands for steps 2 and 3.

**2. Make the cook.** Run the printed command in the background. It starts a separate Claude with no project files or memory.
The pilot gave one agent three stories
at once, and that worked.

**3. Check the cook.** Read the agent's report and the new scripts. Look at:

- Does every reading and clock time match the story?
- Is anything hidden that the cook would know, or shown that they would not?
- Is `responds_well` realistic, using only what the cook owns and can see?
- Are the temperatures believable in `temps.csv`? Is any `unexplained` effect recorded with its size?
- Could a person answer each helper question from a log?

- Did the agent stay in its folder? Its report should say if it looked anywhere else.

If something is wrong, send the agent back with the second command from step 1 and the point from the story. Do not mention
the app. After the freeze, use `prepare.py new --redo 163` instead, which allows changes to that story only.

**4. Freeze it.**

```
py -3.14 scenarios/prepare.py collect FOLDER
py -3.14 -m pytest -q scenarios/tests
```

`collect` copies nothing if a finished cook changed, or if a file changed both here and there, or if a story
changed here since the folder was made. Change the story's status in `README.md` to "Cook made". Commit now, before going on.

**5. Set up the app.** Add `app_setup/<story>.json`: the `profile` and `pull_f` this cook would pick, and `why`. Use the app's
own choices, in `roastcmd/profiles.py`, not the reading at which the script takes the food out. `make_cook` in `run_app.py` also
assumes no sear, a hot oven and a covered rest: check that this fits the story.

- A bone-in roast: add `"bone_in": true`. Left out, the app is told it is boneless.
- The food is entered as going in once and coming out once. Putting it back to keep warm is left out on purpose. If a cook
  puts it back to finish cooking, `app_entries` in `run_app.py` needs a change first.

- No profile for the cut: use the closest one and add `stand_in`, saying what differs. The missing profile is the first
  finding.
- The app or the adapter cannot run it at all: use `{"not_run": "reason"}`, and still write
  a short results page that says why.

**6. Run it.**

```
py -3.14 -m scenarios.run_app --story 163
```

Read the reports in `scenarios/out/`. Before you call something a finding, check that `run_app.py` did not cause it: what
did it enter, when, and would the cook have entered that? If you fix the adapter, run the finished stories again and say whether
their results changed.

**7. Judge it.** Write `results/<story>.md` like the others: each helper question, for both kits, with the time and
the app's words. Say what depends on your choices. Give credit for weak hints, and say why they were weak.

**8. Open a PR.** In `README.md`, change the story's status to "Judged", link its results page and
empty its "What is new" cell. Run `py -3.14 -m pytest -q tests/test_scenarios.py scenarios/tests` and `ruff check`. Put the results table
in the PR. Do not file issues for what the app got wrong unless asked: list them in the results file.

## Working at the same time as others

Each story has its own files, so stories in different PRs rarely clash. The table in `README.md` is shared: expect a
small merge there. `simulate.py`, `tests/test_simulate.py`, `NOTES.md` and `run_app.py` are shared too. If your story needs a
change to one of them, keep it small, and let one PR with such a change merge before the next one starts.
