"""A made-up lens and housing for the tests of the finished white box."""

import json
import math
from pathlib import Path

import numpy as np

from whitebox_maker.housing_outline import Housing, Section
from whitebox_maker.ray_transfer import Clipping, Invariants, RayTransfer
from whitebox_maker.surrogate_file import Surrogate, Wavelength
from whitebox_maker.zemax_archive import sha256_of

RADIUS_MM, FIELD_DEG = 6.0, 15.0
FRONT_MM, BODY_MM, FOCAL_MM = 20.0, 30.0, 50.0  # a thin lens on the back of the body
OPENING_MM = 14.0  # light further from the axis than this at the back is stopped

RAYS = {"rays": 1000, "rays_compared": 900, "rays_wrongly_passed_or_blocked": 0}
GOOD = {"image_max_mm": 1e-6, "path_max_waves": 1e-4} | RAYS


def surrogate(focal_mm: float = FOCAL_MM, wavelengths: int = 13) -> Surrogate:
    """The fit of the made-up lens; its focal length grows a little with the wavelength."""
    domain = Invariants(RADIUS_MM, math.sin(math.radians(FIELD_DEG)))
    generator = np.random.default_rng(1)
    size = np.sqrt(generator.random((1500, 2))) * [domain.radius_mm, domain.sine]
    angle = 2 * np.pi * generator.random((1500, 2))
    x, y = size * np.cos(angle), size * np.sin(angle)
    rays = np.column_stack([x[:, 0], y[:, 0], x[:, 1], y[:, 1]])
    entries = []
    for um in np.linspace(0.8, 1.1, wavelengths):
        at_back = rays[:, :2] + (FRONT_MM + BODY_MM) * rays[:, 2:]
        direction = rays[:, 2:] - at_back / (focal_mm * (1 + 0.01 * (um - 0.95)))
        blocked = np.hypot(*at_back.T) > OPENING_MM
        transfer, clipping = RayTransfer(domain, 3), Clipping(domain, 3)
        transfer.fit(rays, np.hstack([at_back, direction]), np.full(len(rays), 70.0))
        clipping.fit(rays, blocked)
        entries.append(Wavelength(round(float(um), 4), transfer, clipping, {"sampled": dict(GOOD)}))
    source = {
        "archive": "made_up.zar",
        "opticstudio": "24.1",
        "domain_sampled": {"pupil_radius_mm": RADIUS_MM, "largest_field_deg": FIELD_DEG},
        "interpolation_leave_one_out": {"image_max_mm": 2e-6, "path_max_waves": 5e-5},
        "zemax_reference_rays": {"image_max_mm": 1e-6} | RAYS,
    }
    back = FRONT_MM + BODY_MM
    return Surrogate("made_up", "test", source, domain, back, FRONT_MM, back + focal_mm, entries)


def write_fit(path: Path, **options) -> Path:
    """The fit's file."""
    surrogate(**options).write(path)
    return path


def housing(length_mm: float = BODY_MM, front_radius_mm: float = 12.0) -> Housing:
    """A housing with a thread at end A and a painted ring near end B."""
    return Housing(
        (
            Section(0.0, 4.0, front_radius_mm, front_radius_mm, "knurl"),
            Section(4.0, length_mm - 8, 18.0, 18.0),
            Section(length_mm - 8, length_mm - 4, 18.0, 18.0, band=True),
            Section(length_mm - 4, length_mm, 18.0, 16.0),
        ),
        "silver",
    )


def write_samples(folder: Path, maker_file: Path | None = None, **changed) -> Path:
    """The record that sampling the made-up lens would leave (no rays)."""
    folder.mkdir(parents=True, exist_ok=True)
    info = {
        "archive": "made_up.zar",
        "field_angles_deg": [0.0, 7.0, 10.0],
        "own_pupil_radius_mm": 4.0,
        "settings_as_authored": {"aperture_type": "EntrancePupilDiameter"},
    }
    if maker_file:
        info["vendor_files"] = {"zar": maker_file.name, "zar_sha256": sha256_of(maker_file)}
    (folder / "info.json").write_text(json.dumps(info | changed), encoding="utf-8")
    return folder
