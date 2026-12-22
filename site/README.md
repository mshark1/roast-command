# The landing page

A single static page for people who have not seen Roast Command: what it is, a 3D roast they can turn
over, screenshots, how to run it and how to help. No build tool; plain HTML, CSS and one module.

```
python site/build.py          # builds _site/ (ignored by git)
python -m http.server -d _site
```

`build.py` copies the 3D viewer (`web/roast3d/`, `web/vendor/`), the five models in `assets/` and four
screenshots from `web/screens/` next to the page, so they are never kept twice. The cut list in `site.js`
mirrors `web/js/looks.js`; `tests/test_site.py` checks that the files exist and that the dashboard has
the same ones. Add a cut in both places.

Publishing uses `site/pages-workflow.yml`. It is not in `.github/workflows/` yet, because a token without the
`workflow` scope can't add files there. To switch it on: copy it to `.github/workflows/pages.yml`, set
Settings > Pages > Source to GitHub Actions, then run it from the Actions tab.

Keep the page's claims in step with the README: the accuracy figures and the safety text are copied from
it, and the README is the one to change first.
