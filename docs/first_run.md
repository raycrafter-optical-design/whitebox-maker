# The first run in OpticStudio

The rules that plan a sampling have been tested with stand-ins only. This is the first try in
OpticStudio, on two lenses whose white boxes are known already. The predictions were written before
the run. It takes about 20 minutes at the PC, most of it waiting.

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
