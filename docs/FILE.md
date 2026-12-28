# The finished white box: `<Maker>_<Part>.raycrafter-whitebox`

One file holds everything that a program needs to list a lens, draw it and trace light through it. It
is JSON text (UTF-8) with data only: nothing in it is ever run, and it holds no paths of the computer
it was made on. `whitebox-maker build` writes it, `read_white_box` reads and checks it.

## An example

Shortened: the numbers of the fit are left out.

```json
{
 "format": "raycrafter-whitebox",
 "version": "1.0",
 "maker": "Acme",
 "part_number": "SL-50",
 "kind": "scan lens",
 "sides": {"input": "scan mirror", "output": "focus", "focus": "output"},
 "maker_field_deg": 11.5,
 "housing": {
  "colour": "silver",
  "ends_behind_output_plane_mm": 0.0,
  "sections": [
   {"start_mm": 0, "end_mm": 4, "start_radius_mm": 12, "end_radius_mm": 12, "marking": "knurl"},
   {"start_mm": 4, "end_mm": 34, "start_radius_mm": 18, "end_radius_mm": 18}
  ]
 },
 "made_from": {
  "maker_files": [{"name": "SL-50.zar", "sha256": "9f86d081..."}],
  "tool": "whitebox-maker 0.0.1",
  "date": "2026-12-28",
  "verdict": "pass"
 },
 "fit": {"format": "blackbox-ray-transfer", "version": 1, "...": "..."}
}
```

## Versions

`version` is text, `major.minor`. A new **minor** version only adds fields that a reader can do
without. A new **major** version changes what a field means. So a reader

- passes over every field it does not know, and
- refuses a file with a newer major version, and says that a newer program is needed.

The fit has a version of its own (see [FORMAT.md](../whitebox_maker/FORMAT.md)), which a reader checks
too.

## The fields

Lengths are in mm, wavelengths in nm (inside the fit: µm), angles in degrees. "Input" is where light
goes into the lens as it was fitted, "output" where it comes out. A field that is there but wrong (text
for a number, a negative length) makes the file refused, also where the field is optional.

### Needed

| Field | What it is |
|---|---|
| `format` | `raycrafter-whitebox` |
| `version` | see above |
| `maker` | who makes the lens |
| `part_number` | its part number or product name, without the maker. `maker`, a space and `part_number` are the lens's full name, by which other files refer to it |
| `kind` | `microscope objective`, `scan lens`, `tube lens` or `other` |
| `fit` | the fit, exactly as [FORMAT.md](../whitebox_maker/FORMAT.md) has it |

### Optional

| Field | What it is | If it is missing |
|---|---|---|
| `listed_name` | what to call it in a list | the full name |
| `description` | one sentence | one is made from the fit: what was sampled, how wide, at which wavelengths |
| `notes` | what a user should know that the numbers do not show | nothing is shown |
| `sides.input`, `sides.output` | what the two sides are called | by the kind: `back aperture` and `sample`; `scan mirror` and `focus`; `objective` and `image`; for `other`, `input` and `output` |
| `sides.focus` | the side that parallel light is focused on: `output`, `input`, or `none` | worked out from the fit: `output` if parallel light comes to a focus behind the lens, else `none` |
| `input_stop_radius_mm` | the radius of a real stop on the input plane of the maker's file. The fit was made without it, so a program that traces light must stop the light beyond it | there is no stop, only what the lens itself blocks |
| `maker_field_deg` | the largest angle to the axis in the maker's own file. The fit may go further; there the maker does not say how good the lens is | not known: say nothing about it |
| `scan_mirror_distance_mm` | how far in front of the lens's body the scan mirror belongs | for a scan lens, the distance from the input plane to the body, as makers' files have their stop where the mirror goes. For other kinds there is none |
| `numerical_aperture` | the NA that the maker states, on the output side | not stated |
| `cover_glass_mm`, `water_behind_cover_glass_mm` | the cover glass, and the water behind it, that the objective is corrected for in the maker's file | not stated |
| `transmission` | the share of light the whole lens passes: `wavelengths_nm` and `values` (0 to 1), lists of the same length, from short to long, and `source`, who measured it. In between it is a straight line, outside it is unknown | not known. It is not 100 % |
| `same_optics_as` | full names of lenses with the same glass inside and another coating | none are known |
| `coated_for_nm` | the wavelength that this one of them is coated for | not stated |
| `drawn_radius_mm` | the radius the lens is drawn at where its housing is not. It stops no light | as wide as the light that gets through, at the middle wavelength, where it goes into the body or comes out |
| `housing` | what the lens looks like, see below | a plain body is drawn |
| `made_from.maker_files` | the maker's files that were sampled: `name`, and `sha256` if it is known. The first is the one that was opened | the name in the fit's `source.archive` |
| `made_from.tool`, `.date` | what made this file, and when (`year-month-day`) | not known |
| `made_from.verdict` | `pass` or `fail`: whether the fit was within the limits of the tool that made it | not known: say so |

### The housing

It is a picture only and takes no part in tracing.

| Field | What it is | If it is missing |
|---|---|---|
| `sections` | needed: lengths of the housing, end to end, from end A (the input) to end B (the output) | |
| `sections[].start_mm`, `.end_mm` | needed: from end A. The first starts at 0, each next one where the last ended | |
| `sections[].start_radius_mm`, `.end_radius_mm` | needed: the radius at each | |
| `sections[].marking` | `""`, `"knurl"` (a thread or a knurl) or `"scale"` | nothing on it |
| `sections[].band` | `true` for a painted ring | `false` |
| `colour` | `silver`, `graphite` or `blue` | drawn grey |
| `joint_mm` | for a housing in two halves that move apart (a correction collar): how far from end A they meet | it is one piece |
| `ends_behind_output_plane_mm` | how far end B is behind the fit's output plane, where the lens ends in the maker's Zemax file. Less than 0: in front of it | 0 |

## What is not in the file twice

These follow from the fit, so they are not fields: the focal length (at its middle wavelength), the
wavelengths, the length of the lens's body, the widest angle and beam, the errors against Zemax, the
version of OpticStudio and the name of the file that was sampled. `read_white_box` works them out. The
*verdict* is a field, as the limits may change after the file was made.

A lens in immersion cannot be held yet: the fit has air on both sides.

## Reading one

```python
from whitebox_maker.white_box_file import read_white_box
from whitebox_maker.surrogate_file import from_dict

box = read_white_box("Acme_SL-50.raycrafter-whitebox")
print(box.name_in_lists, box.focal_length_mm, box.wavelength_ranges_nm)
rays_out, path_mm, passed = from_dict(box.fit).trace(rays_in, wavelength_um=0.92)
```

`read_white_box` checks every field above and that the fit is whole, and raises `WhiteBoxError` with a
message for the user. It needs numpy only; to use it elsewhere copy `white_box_file.py` and
`housing_outline.py`.
