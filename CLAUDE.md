# whitebox-maker: instructions for coding agents (and humans)

Makes a white box (a fit to what a lens does to rays) from a maker's Zemax black box, and the
outline of its housing from a STEP file, for RayCrafter.

- **No maker's file is ever committed**, nor rays sampled from one: no `.zar`, `.zmx`, `.ZBB`,
  `.ZDA`, `.step`. Tests use small made-up lenses and housings. A test on real files takes their
  folder from an environment variable and is skipped without it.
- **The black box is never opened.** Zemax traces rays through it; nothing else is read from it.
- **For people who have not seen our code.** Commands, messages and the README in plain words. An
  error says what to do next.
- **One finished file per lens**: its format is in `docs/FILE.md`. A new optional field is a new minor
  version; a change of meaning a new major one. No path or name of the user ever goes into it.
- **No tables by lens name.** What a lens needs is worked out from its file or asked of the user.
- Code: descriptive names, units in names or comments (`_mm`, `_um`), NumPy docstrings and type
  hints on public functions, lines to 100 characters, files under about 1000 lines.
- Before a commit: `uv run pre-commit run --all-files` and `uv run pytest`. Commit messages say what
  changed, plainly.
- Only the sampling needs OpticStudio and Windows. Everything else runs and is tested anywhere.
- Fixes and features go on a branch with a pull request into `main`.
