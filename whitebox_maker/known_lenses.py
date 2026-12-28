"""What is set by hand for the lenses tried so far, looked up by the lens's name.

**These tables are to go.** What a lens needs will be worked out from its file or asked of the
user. Until then they are all here, and nowhere else.

A lens is found when a key below is part of its name (case ignored). The name is the one given
with ``--name``, or the maker's file name. A lens that is in no table gets the usual choices
(``sampling_domain.py``), and cannot be sampled with ``--range``.
"""

from __future__ import annotations

from typing import Any


def of_lens(table: dict[str, Any], name: str, usual: Any = None) -> Any:
    """The entry of ``table`` whose key is part of ``name`` (case ignored), else ``usual``."""
    found = [value for part, value in table.items() if part.lower() in name.lower()]
    return found[0] if found else usual


# For --range: (shortest um, longest um, number of spread wavelengths). The SL50's range is its
# file's title's; the LSM ones reach from 0.75 um past the longest required wavelength, the
# LSM04's to the end of its reverse file's waveband. A lens's name must match one entry only.
RANGES = {
    "SL50": (0.68, 1.60, 10),
    "LSM54-850": (0.75, 1.07, 6),
    # From the shortest wavelength of the other LSM lenses to a little past its file's longest, 1.15
    "LSM54-1050": (0.75, 1.20, 7),
    "LSM04": (0.75, 1.38, 9),
    # Cousa's full range (Pacific Optica: 800 to 1300 nm; its primary band is 910 to 930 nm)
    "Cousa": (0.80, 1.30, 8),
    "TL200": (0.68, 1.60, 10),
    "FTH100": (1.062, 1.066, 3),  # a 1064 nm lens: its file's three wavelengths
}
# Where a lens has its own, these replace ``sample_blackbox.REQUIRED_UM`` and ``BETWEEN_UM``
# (Cousa's box is for 800 to 1300 nm, and the 1.09 to 1.12 um wavelengths are the ones its file
# stores beside its 0.91 to 0.93 um ones).
REQUIRED_BY_LENS = {
    "Cousa": [0.80, 0.91, 0.92, 0.93, 1.09, 1.10, 1.12, 1.30],
    "FTH100": [1.064],
}
BETWEEN_BY_LENS = {
    "Cousa": [0.86, 1.00, 1.20],
    "FTH100": [],
    # The usual ones, and one in each of the two wide steps from 0.95 um to its file's 1.15 um
    "LSM54-1050": [0.84, 0.86, 0.88, 1.00, 1.10],
}
# A lens used outside the range of its maker's file is sampled in more than one run, one per
# band, as Zemax holds 24 wavelengths at most. ``RANGES`` is the first band (infrared); the
# others are explicit lists, um (``--range`` runs them all, ``--band`` one).
# Cousa is also used backwards, to collect fluorescence (raycrafter#299), so it is sampled from
# 0.40 um. 0.45, 0.51 and 0.65 um are required, and anything between 0.40 and 0.675 um may be
# asked for, so that sweep is dense, and denser towards the blue where glass dispersion is
# steepest. The last three bridge the gap to the infrared band's 0.80 um.
EXTRA_BANDS = {
    "Cousa": {
        "visible": [
            0.40,
            0.42,
            0.44,
            0.45,
            0.47,
            0.49,
            0.51,
            0.535,
            0.56,
            0.59,
            0.62,
            0.65,
            0.675,
            0.71,
            0.75,
            0.78,
        ]  # fmt: skip
    }
}

# The largest field angle (degrees) to sample, where ``sampling_domain.FIELD_FACTOR`` times the
# file's own is not enough. In the samples of December 2026, 91 to 100 % of each of these lenses'
# own beam still passed in the last tenth of the field, so the limit was the sampling's, not the
# lens's.
SAMPLED_FIELD_DEG = {
    # +-5 deg is the maker's usable scan; the corner of that square is 7.06 deg, just outside the
    # 7 deg sampled before. (Used backwards, a point 2 mm off the axis is at 5.7 deg:
    # raycrafter#299.) Both bands: ``fit_blackbox`` merges only bands of one domain.
    "Cousa": 8.5,
    # A galvo pair at +-11.5 deg (the file's largest field) has its corner at 16.2 deg
    # (raycrafter#575)
    "SL50": 16.5,
    "TL200": 5.0,  # the file's own largest is 3.16 deg, at an image height of 11 mm
    # A precaution: the files' own largest, 10.6 and 14.5 deg, are already the corners of a scan
    "LSM04": 16.0,
    "LSM54-850": 21.0,
    # Its sister lens, the LSM54-850, with the same pupil, scan range and barrel, starts to cut its
    # own 6 mm beam at 17 deg and passes 54 % of it at 20.5 deg. A little further, so that most of
    # the fall-off is inside even if this lens's rims are slightly wider.
    "LSM54-1050": 24.0,
}
# The pupil margin (mm) of a lens that needs another than ``sampling_domain.PUPIL_MARGIN_MM``
PUPIL_MARGIN_BY_LENS_MM = {
    "SL50": 4.0,  # to 6 mm: the beam walks between two scan mirrors (4.75 mm on one bench)
    "TL200": 6.0,  # to 16 mm: the wings of a Gaussian beam from a scan system pass 13 mm
}
# Times the usual number of rays, so that they lie about as close together in the wider domain
# (its volume goes as field squared times pupil radius squared)
RAYS_FACTOR = {
    "SL50": 2.0,
    "Cousa": 1.5,
    "TL200": 2.5,
    "LSM04": 1.5,
    "LSM54-850": 1.5,
    "LSM54-1050": 2.0,
}

# A file whose scan is in mirrors between its stop and the box: the mirrors are removed
# (``prepare_box.unfold_before_box``) and these field angles (degrees, along y) take their place
UNFOLDED_FIELD_ANGLES_DEG = {"FTH100": [0, 14.14, 20]}

# Fields beyond the file's own, near the edge of the wider sampling, at which Zemax's own rays
# test the fit: (x, y) in the file's own field unit (degrees, or mm of image height)
WIDE_FIELDS = {
    "Cousa": [(0.0, 8.0)],  # the corner of the maker's usable +-5 deg scan is at 7.06 deg
    "LSM04": [(0.0, 15.0)],
    # Beyond the file's 14.5 deg: before the fall-off is expected, and well into it
    "LSM54-1050": [(0.0, 17.0), (0.0, 20.0)],
    "LSM54-850": [(0.0, 20.0)],
    # (10.15, 10) deg is 14.1 deg from the axis: the corner of a galvo pair scanned +-10 deg
    "SL50": [(0.0, 13.8), (0.0, 14.1), (0.0, 16.0), (10.15, 10.0)],
    "TL200": [(0.0, 16.5)],  # image heights: 16.5 mm is about 4.7 deg
}

# A glass of the maker's file replaced by a model glass before sampling
# (``zemax_replaced_glass.py``). Cousa's file ends in sea water, standing for the tissue behind
# its coverslip; water is used in its place.
REPLACED_GLASS = {
    "Cousa": {
        "from": "SEAWATER",
        "surfaces": [5, 6, 7],
        "nd": 1.3337519158512512,
        "vd": 68.74980740819277,
        "dpgf": -0.2401314782129419,
        "to": "water (Daimon and Masumura, 20 C) as a model glass fitted at 0.91 to 0.93 um",
        "reason": "the file's SEAWATER stands for the tissue behind the coverslip",
    }
}
