# whitebox-maker

> **In progress.** The fit is tested on seven real lenses. That the tool plans the sampling of any
> lens by itself is new, and not yet tried in OpticStudio: see [the first run](docs/first_run.md).

Some lens makers give out their lenses only as Zemax "black boxes": Zemax traces light through
them, but nobody can see the prescription, and no other program can read them.

This tool makes a **white box**: a file that says what the lens does to every ray, fitted to rays
that Zemax traced through the black box. [RayCrafter](https://raycrafter.org) can use it like any
other lens. How it works, in a few sentences: [Black-box lenses](https://raycrafter.org/black-boxes.html).

- **To make one** you need the maker's Zemax file and OpticStudio (Windows, with a licence). The
  maker's STEP file, if there is one, gives the picture of the housing.
- **To use one** you need neither.

The black box is never opened: the tool only asks Zemax to trace rays through it. Whether you may
pass on what you make is between you and the lens's maker. This repository holds no maker's files.

## Making one

You need the maker's file: a Zemax archive (`.zar`), or a lens file (`.zmx`) with its black box
(`.ZBB`) in the same folder. If the maker offers files for both directions, take the one where the
light comes from far away and is focused behind the lens. (For a scan lens it is often called
"forward", for a tube lens "reverse".)

**1. Install**, on the Windows PC that has OpticStudio, in this repository's folder:

    pip install ".[zemax]"

**2. See what would be done.** This takes about a minute and samples nothing yet:

    whitebox-maker sample <maker's file> <folder> --plan-only

It prints what it found in the maker's file, what it will sample and why, and how long that takes.
It works out everything from the file and from a few rays. Read the lines on wavelengths, field
and beam: they are the limits within which the white box can be used later.

**3. Sample.** The same command without `--plan-only`, and with any of these if the plan does not
cover how you use the lens:

| If | add |
|---|---|
| you use other wavelengths than the maker's file has | `--from-nm 750 --to-nm 1300` |
| you want one wavelength to be exact, not interpolated | `--include-nm 1064` |
| light enters at steeper angles (degrees from the axis) | `--field-deg 20` |
| your beam at the front of the lens is wider, or wanders further from the middle (mm across) | `--beam-mm 14` |

Many makers' files hold only a few wavelengths, though the lens is good for more, so the first row
is the one most often needed. The tool never goes outside the file's wavelengths without being
asked. If the black box does not work at some you asked for, it says so and samples the rest.

For example:

    whitebox-maker sample MyLens.zar MyLens --from-nm 750 --to-nm 1300

It takes some minutes. Everything goes into the folder you named, which can be copied to another
computer. Run it again with other options as often as you like: earlier samples are kept in
`superseded`.

**4. Fit the white box**, on any computer (`pip install .`):

    whitebox-maker fit <folder> <lens>.json

It prints how far the white box is from Zemax and ends with `FIT PASS` or `FIT FAIL`. What the
file holds is described in [FORMAT.md](whitebox_maker/FORMAT.md). `--help` after either command
lists all of its options.

**What does not work yet:** immersion objectives (a lens must have air on both sides), and files
where the light starts at the focus. The tool says so.

## The housing

For the picture of the lens's housing, from the maker's STEP file (on any computer):

    pip install ".[step]"
    whitebox-maker housing <maker's file>.step

It writes the outline (`.housing.json`) and a picture of it to look at.

## Checking the fits

To check the fits against your own real files, set `WHITEBOX_MAKER_REAL_FILES` to their folder
and run `pytest` (see `tests/test_real_files.py`).

## Licence

MIT
