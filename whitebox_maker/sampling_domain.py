"""How far each black box is sampled (``sample_blackbox.py``): field, pupil and number of rays.

A lens that is in no table of ``known_lenses.py`` has the usual domain: ``FIELD_FACTOR`` times
its file's largest field, and its file's entrance pupil radius plus ``PUPIL_MARGIN_MM``.
"""

from __future__ import annotations

from whitebox_maker.known_lenses import (
    PUPIL_MARGIN_BY_LENS_MM,
    RAYS_FACTOR,
    SAMPLED_FIELD_DEG,
    of_lens,
)

PUPIL_MARGIN_MM = 3.0  # added to the file's entrance pupil radius
FIELD_FACTOR = 1.2  # times the file's largest field angle


def sampling_request(name: str) -> dict[str, float | None]:
    """What is asked of the sampling of the lens ``name``; written to its ``info.json``."""
    return {
        "field_factor": FIELD_FACTOR,
        "field_at_least_deg": of_lens(SAMPLED_FIELD_DEG, name, None),
        "pupil_margin_mm": of_lens(PUPIL_MARGIN_BY_LENS_MM, name, PUPIL_MARGIN_MM),
        "rays_factor": of_lens(RAYS_FACTOR, name, 1.0),
    }
