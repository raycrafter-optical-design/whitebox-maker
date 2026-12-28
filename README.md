# whitebox-maker

> **In progress.** The fit is tested on seven real lenses. That the tool plans the sampling of any
> lens by itself is new, and not yet tried in OpticStudio: see [the first run](docs/first_run.md).

Some lens makers give out their lenses only as Zemax "black boxes": Zemax traces light through
them, but nobody can see the prescription, and no other program can read them.

This tool makes a **white box**: a file that says what the lens does to every ray, fitted to rays
that Zemax traced through the black box. [RayCrafter](https://raycrafter.org) can use it like any
other lens. How it works, in a few sentences: [Black-box lenses](https://raycrafter.org/black-boxes.html).

- **To make one** you need the maker's Zemax file and OpticStudio (Windows, with a licence).
- **To use one** you need neither.

The black box is never opened: the tool only asks Zemax to trace rays through it. Whether you may
pass on what you make is between you and the lens's maker. This repository holds no maker's files.

The finished white box is **one file for each lens**, such as `Acme_SL-50.raycrafter-whitebox`. It
holds what the lens does to light, its name, what its housing looks like and where all that came
from. This is how `whitebox-maker show` draws it (the lens is made up):

![A made-up scan lens: light goes in at the left and is focused at the right](docs/made_up_lens.png)

## From the maker's files to a finished white box

You need the maker's **Zemax file**: an archive (`.zar`), or a lens file (`.zmx`) with its black box
(`.ZBB`) in the same folder. If the maker offers files for both directions, take the one where the
light comes from far away and is focused behind the lens. (For a scan lens it is often called
"forward", for a tube lens "reverse".) The maker's **STEP file**, a drawing of the housing, is
optional: without it a plain body is drawn.

**1. Install.** On the Windows PC that has OpticStudio, with Python 3.12 or 3.13, in a command window
in this repository's folder:

    pip install ".[zemax,step]"

**2. See what would be done.** This takes about a minute:

    whitebox-maker sample MyLens.zar MyLens-plan --plan-only

Read the lines on wavelengths, field and beam: they are the limits within which the white box can be
used later. Many makers' files hold only a few wavelengths, though the lens is good for more. If the
plan does not cover how you use the lens, add any of these to the next command:

| If | add |
|---|---|
| you use other wavelengths than the maker's file has | `--from-nm 750 --to-nm 1300` |
| you want one wavelength to be exact, not interpolated | `--include-nm 1064` |
| light enters at steeper angles (degrees from the axis) | `--field-deg 20` |
| your beam at the front of the lens is wider, or wanders further from the middle (mm across) | `--beam-mm 14` |

**3. Make it.** Say who makes the lens, its part number, and whether it is a `scan lens`, a
`tube lens`, a `microscope objective` or `other`:

    whitebox-maker make MyLens.zar MyLens.step --maker Acme --part-number SL-50 --kind "scan lens"

It reads the housing, traces rays in OpticStudio (some minutes), fits the white box, and puts all of
it into one file. **If it stops with a question, add the answer to the same command and run it
again.** What is done is not repeated. For most lenses with a STEP file it asks two things:

- *Which way round is the housing?* A STEP file does not say. Look at `housing.png`, in the folder
  named after the maker's file, and add `--housing-light-enters left` or `right`.
- *Which end fits?* The housing is often a few mm longer than the lens in the Zemax file, as a thread
  sticks out. Add `--housing-fits B` if the extra length is at the end where light goes in.

**4. Look at the picture** it made, beside the finished file. Light goes in at the left. Is the thread
at the right end? Do the rays come out of the housing, not through its side? Does it say PASS?

That is all: the `.raycrafter-whitebox` file is the finished white box.

**What does not work yet:** immersion objectives (a lens must have air on both sides), and files
where the light starts at the focus. The tool says so. If the black box does not work at some
wavelengths you asked for, it says so too and samples the rest.

### Saying more about the lens

A measured transmission, a note, the NA: none of it is needed, all of it is useful. `make` and `build`
take each as an option (`--help` lists them), or from a text file. This writes one with an
explanation of every line, and with what the fit and the samples say filled in:

    whitebox-maker build MyLens/fit.json --samples MyLens/samples --template MyLens/facts.toml

`make` uses `facts.toml` in its folder by itself; to `build`, give it with `--facts`.

### Without OpticStudio on your own computer

Only the sampling needs it. Copy the folder that `make` made, and the maker's files, to any other
computer (`pip install ".[step]"`), and run the same command there: it goes on from the samples.

## One step at a time

`make` runs these. Use them to repeat one step in another way.

| Command | does |
|---|---|
| `whitebox-maker sample <maker's file> <folder>` | traces rays through the black box, in OpticStudio. Earlier samples are kept in `superseded` |
| `whitebox-maker fit <folder> <fit>.json` | fits the white box; prints how far it is from Zemax, and `FIT PASS` or `FIT FAIL` |
| `whitebox-maker housing <file>.step` | reads the housing's outline (`.housing.json`) and draws it |
| `whitebox-maker build <fit>.json --housing <outline>.json ...` | puts them and what you say of the lens into one file |
| `whitebox-maker show <file>.raycrafter-whitebox` | checks a finished file and draws it |

The outline is a short text file that can be edited, or typed from a drawing if there is no STEP file.
Many STEP files show a thread as a smooth cylinder: put `"marking": "knurl"` on that section to have
it drawn as a thread. (`make` keeps the outline as `housing.json` in its folder, and uses it as you
left it.)

## The files

What is in a finished white box, and how to read one in a program of your own:
[docs/FILE.md](docs/FILE.md). The fit inside it: [FORMAT.md](whitebox_maker/FORMAT.md).

## Checking the fits

To check the fits against your own real files, set `WHITEBOX_MAKER_REAL_FILES` to their folder
and run `pytest` (see `tests/test_real_files.py`).

## Licence

MIT
