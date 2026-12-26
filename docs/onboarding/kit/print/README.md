# Printing the welcome kit

`python docs/onboarding/kit/print/build.py` makes four PDFs, US Letter, black on white, in `out/`:

| File | Print it |
|---|---|
| `letter.pdf` | One page, heavier paper |
| `quick-start.pdf` | One sheet, both sides, flip on the long edge |
| `probe-tip.pdf` | Ten cards, 3.5 x 2 in each, on card stock; cut on the dashed lines |
| `mission-log.pdf` | One side; one per cook |

Print at 100% ("Actual size"), or the cards come out small.

It needs `requirements-browser.txt` and a browser (`PW_CHANNEL=chrome` uses an installed Chrome).
`--name`, `--contact`, `--date`, `--report-by` and `--number` fill in the letter. Whatever is left out is a
line to write on. `out/` is ignored by git, because a filled letter names a guest: do not commit one.

The letter's words are in `../../letter/letter-main.md` and the safety box is the README's list, whole; edit
them there. The build stops if text no longer fits its page. `repo-qr.svg` was made offline and holds only
`https://github.com/mshark1/roast-command`, with no redirect or tracking.
