# whitebox-maker

> **In progress.** Not ready for use yet, and so far tested on seven lenses only.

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

On the Windows PC that has OpticStudio, in this repository's folder:

    pip install ".[zemax]"
    whitebox-maker sample <maker's file> <folder> --range

The maker's file is a Zemax archive (`.zar`), or a lens file (`.zmx`) with its black box (`.ZBB`)
beside it. `--range` samples many wavelengths; so far it knows only the lenses tried
(`whitebox_maker/known_lenses.py`). Without it, only the file's own wavelengths are sampled.

Then, on any computer (`pip install .`), fit the white box to the samples:

    whitebox-maker fit <folder> <lens>.json

It prints how far the white box is from Zemax and ends with `FIT PASS` or `FIT FAIL`. What the
file holds is described in [FORMAT.md](whitebox_maker/FORMAT.md). `--help` after either command
lists its options.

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
