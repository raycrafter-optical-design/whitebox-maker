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

## Licence

MIT
