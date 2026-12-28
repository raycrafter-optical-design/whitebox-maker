# The first run in OpticStudio

The rules that plan a sampling had been tested with stand-ins only. This was the first try in
OpticStudio, on two lenses whose white boxes were known already. The predictions were written before
the run, and are left as they were.

## The result (28 December 2026, OpticStudio 24.1.3)

**Every prediction was met**, and both lenses ended with `FIT PASS`. Where a range was predicted:

| | SL50-2P2 | Cousa, 910 to 930 nm | Cousa, 405 to 1300 nm | FTH100-1064, plan only |
|---|---|---|---|---|
| Field, beam | 16.5 deg, 12 mm | 9 deg, 27 mm | 9 deg, 27 mm | 29 deg, 20 mm |
| Sampling took | 66 s | 110 s | 139 s | 13 s |
| Rays traced | 72 % | 56 to 58 % | 56 to 58 % | |
| Order, bands | 7, one | | 11, two that meet at 618 nm | |
| Lens front, output plane, image (mm) | 37.8370, 88.7275, 115.1165 | | -1.0000, 64.1163, 84.1221 | |
| EFL, largest difference from the prediction | 0.0002 mm | | 0.0001 mm | |
| Test rays beside the rim on the wrong side, wide fields | 63 of 65,739 | | 32 of 131,478 | |
| Fit took | 94 s | | 918 s | |

Taking the sea water out from behind the Cousa therefore does not matter.

**Against the white boxes known before**, with 60,000 rays at each of 24 wavelengths, also between the
sampled ones, within the beam and field of the maker's file: the rays meet the image within
0.0025 um (SL50-2P2) and 0.0008 um (Cousa), the paths agree within 0.0002 and 0.0006 waves, and no
ray is stopped by one and passed by the other. In the whole domain that both have, it is 0.010 and
0.0013 um, 0.0009 and 0.0015 waves, and at most 78 of 60,000 rays, all beside the rim.

**Not predicted:**

- The Cousa's fit took 15 minutes and said nothing. It now takes about a third of that, and prints each
  wavelength.
- The rays beside the rim were written down but not judged. They are now, with a wide limit
  (`RIM_LIMIT_PERCENT` in `fit_blackbox.py`).
- 773 of the 62,500 rays for the Cousa ended with `error 2` (they miss the surface of the box).
- Each step in OpticStudio ends with `FRU__delta_init(): Attempt to start when running!`, printed by
  OpticStudio. It did no harm.

FTH100-1064 has not been sampled whole. Its own largest field, 28.67 deg, is nearly all stopped by
the lens, which was so for no lens sampled so far.

What follows is what was asked for before the run. It takes about 20 minutes at the PC, most of it
waiting.

- **SL50-2P2**, a scan lens, from the maker's archive (`.zar`), forward direction.
- **Cousa**, an objective, the odd one: a loose `.zmx` with its `.ZBB` beside it, a stop that sets
  the beam, sea water behind a coverslip, and a file for 910 to 930 nm only.

Change nothing in OpticStudio by hand. If a step goes wrong, go on with the next, and keep the
whole output.

## Before you start

- A Windows PC with OpticStudio and Python 3.12 or 3.13. OpticStudio closed.
- The makers' files in a folder outside this repository, here `C:\wb`: the SL50-2P2 archive as
  `C:\wb\SL50-2P2.zar`, and in `C:\wb\Cousa` the files `Cousa_BlackBox.zmx` and
  `Cousa_BlackBox.ZBB` (and the `.ZDA`, if there is one).

In a command window, in this repository's folder:

    pip install ".[zemax]"

## The commands

    whitebox-maker sample C:\wb\SL50-2P2.zar C:\wb\out\SL50 --plan-only
    whitebox-maker sample C:\wb\SL50-2P2.zar C:\wb\out\SL50
    whitebox-maker fit C:\wb\out\SL50 C:\wb\out\SL50.json

    whitebox-maker sample C:\wb\Cousa\Cousa_BlackBox.zmx C:\wb\out\Cousa
    whitebox-maker sample C:\wb\Cousa\Cousa_BlackBox.zmx C:\wb\out\Cousa --from-nm 400 --to-nm 1300
    whitebox-maker fit C:\wb\out\Cousa C:\wb\out\Cousa.json

Each `sample` first probes the lens (lines that begin with `done`, none with `FAILED`), then prints
the plan, then samples, all in one session of OpticStudio.

If there is time, `--plan-only` on any other maker's file is worth a minute each. One with scan
mirrors in front of the lens (FTH100-1064) tests the most: see the last table.

## What counts as a pass

Copy the text of the window to a file; everything below is in it.

### 1. SL50-2P2, from the archive

| What | Predicted |
|---|---|
| The archive opens | `done load`, and no message about a black box |
| Found in the file | 680, 800, 1000, 1300, 1600 nm; beam 4 mm; fields 0, 5, 9, 11.5 deg |
| Wavelengths | 680 to 1600 nm, 17 of them, in one run |
| Field | 16.5 deg (16 to 17 passes), as the lens passes less than 5 % of its own beam there |
| Beam | 12 mm |
| Rays | about 51,000 to fit and 10,000 to test |
| Also tested at | about (0, 12.8), (0, 14) and (8.3, 9.8) deg |
| Time | said: 2 minutes; taken: 1 to 4 |
| After `--plan-only` | `plan.json` and `probe.json` in the folder, no `samples.npz` |
| Rays traced | 70 to 74 % at every wavelength; all others `error 6, vignetting 0` |
| Fit | `FIT PASS`, order 7 or 9, in one band with the usual 8 powers |
| Lens front, output plane, image | 37.8370, 88.7275, 115.1165 mm (to 0.0001) |
| EFL at 680, 800, 1000, 1300, 1600 nm | 50.0045, 50.0233, 50.0282, 49.9927, 49.9198 mm (to 0.0005) |

### 2. Cousa, as the file is

| What | Predicted |
|---|---|
| The loose files open | `done load`; the `.ZBB` is found without `--black-box` |
| Found in the file | 910, 920, 930 nm; beam 20 mm; fields 0, 1.732, 2.449, 3 deg; glass behind the lens |
| Wavelengths | 910 to 930 nm, 17 of them, with the hint to give `--from-nm` and `--to-nm` |
| Field | 9 deg, where the lens still passes 95 % or more of its own beam |
| Beam | 26 mm (27 passes), as no ray further out than about 10.5 mm gets through |

### 3. Cousa, 400 to 1300 nm

| What | Predicted |
|---|---|
| The range | `NOTE`: the black box works only from 405 to 1300 nm |
| The glass behind the lens | `it is taken out` |
| Runs | two, `405-618nm` and `618-1300nm`, 16 and 19 wavelengths, each in its own folder |
| The samples of step 2 | moved to `superseded` |
| Time | said: 5 minutes; taken: 2 to 8 |
| Fit | `FIT PASS`, order 9, 11 or 13; two bands that meet at 0.618 um, or one |
| Lens front, output plane, image | -1.0000, 64.1163, 84.1221 mm (to 0.0001) |
| EFL at 405, 920, 1300 nm | 20.9195, 20.0097, 20.0850 mm (to 0.0005) |

The EFL says whether taking the sea water out matters: the known white box was made with water in
its place, and the lens itself must come out the same.

### 4. FTH100-1064, `--plan-only`

| What | Predicted |
|---|---|
| The mirrors | `mirrors in front of the lens: taken out` |
| Fields | about 0, 10.0, 14.3, 20.1, 28.4 and 28.7 deg, read from the file's nine mirror positions |
| Wavelengths | 1062, 1064 and 1066 nm only: "in effect one wavelength" |
| Field | about 28.7 deg, the file's own largest or a little more |

## What each surprise would mean

- **`This lens cannot be sampled`, or a .NET error, after the probe worked:** a call that no
  stand-in can prove. For step 3 the likeliest is taking a glass out (`working_wavelengths.py`),
  for step 4 going through the configurations (`prepare_box.py`). The details are in `plan.json`.
- **Another field or beam than predicted, but `FIT PASS`:** the few rays of the plan are launched
  by position and direction. If they end elsewhere than the sampled ones, compare `passing` in
  `plan.json` with the rays blocked at the same angle in `samples.npz`.
- **`FIT FAIL` with only "wrongly passed or blocked" over its limit:** the wider field or beam
  makes the fitted edge of the lens too coarse. Sample again with a smaller `--beam-mm` or
  `--field-deg` and compare.
- **`FIT FAIL` in the interpolation, for Cousa:** the runs meet at 618 nm, and those of the known
  white box at 780 nm. More wavelengths per run (`FEWEST_SPREAD` in `sampling_plan.py`) would be
  next.

Send back the text of the window and the folder `C:\wb\out`, but do not add either to this
repository: samples of a maker's black box are never committed.
