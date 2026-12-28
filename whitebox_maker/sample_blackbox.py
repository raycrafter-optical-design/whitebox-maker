"""Sample rays through a maker's black box, for fitting a ray-transfer surrogate (evaluation#26).

This needs OpticStudio, so Windows::

    whitebox-maker sample <maker's file> <output folder>
    whitebox-maker sample <maker's file> <output folder> --range   # many wavelengths
    whitebox-maker sample <file> <folder> --range --band visible   # one band of its runs

The maker's file is a Zemax archive (``.zar``), or a lens file with its black box beside it
(``zemax_archive.opened_lens_file``). Samples already in the output folder are never lost
(``keep_run``): they are moved to its ``superseded/`` once the new run has worked.

With ``--range`` the lens is sampled at ``known_lenses.RANGES``' wavelengths as well as its file's
own, with fewer rays at each: to find out how the surrogate can be interpolated in wavelength. The
same rays are traced at every wavelength. A lens sampled over more than Zemax's 24 wavelengths
(``known_lenses.EXTRA_BANDS``) has one run per band, in ``<output folder>/<band>/``, with the same
rays; ``fit_blackbox`` merges them. If the black box refuses the shortest wavelengths of a band,
the band is sampled from the shortest it takes, and the run says so (``wavelength_fall_back`` in
``info.json``).

Each ray starts at surface 1 (the flat stop in front of the box) and is followed to the surface
just after the box. Its position and direction at both, and the optical path between them, are
saved to ``samples.npz``, with what is needed to read it in ``info.json``.

The rays cover more than the file's own pupil and fields, so that a surrogate can be used with a
wider beam, or with the scan mirror moved. To reach them the entrance pupil and the largest field
are widened (how far: ``sampling_domain.py``); nothing else in the system is changed, and nothing
is saved over it.

The optical path comes from the batch trace by field and pupil coordinates: at a surface short of
the image its "OPD" is the path from the ray's point on surface 1. Before a lens is sampled this
is checked again, with the widened settings, against the ``OPTH`` operand and against a trace
from position and direction. A lens that fails the check is not sampled.
"""

from __future__ import annotations

import datetime
import json
import math
import shutil
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from whitebox_maker import zemax_replaced_glass
from whitebox_maker.known_lenses import (
    BETWEEN_BY_LENS,
    EXTRA_BANDS,
    RANGES,
    REPLACED_GLASS,
    REQUIRED_BY_LENS,
    UNFOLDED_FIELD_ANGLES_DEG,
    WIDE_FIELDS,
    of_lens,
)
from whitebox_maker.prepare_box import fields_as_angles, set_field_angles, unfold_before_box
from whitebox_maker.probe_blackbox import (
    OPERANDS,
    Probe,
    box_surface,
    load_lens_file,
    probe_lens,
    read_settings,
    read_surfaces,
)
from whitebox_maker.pupil import FLOAT_BY_STOP_SIZE, STOP_SURFACE, entrance_pupil_radius_mm
from whitebox_maker.sampling_domain import sampling_request
from whitebox_maker.zemax_archive import black_box_beside, is_archive, opened_lens_file

# Per wavelength, times the lens's own ``known_lenses.RAYS_FACTOR``
FIT_RAYS = 100_000
TEST_RAYS = 20_000  # drawn separately, to measure the error of a fit
CHECK_RAYS = 40
# Wavelengths that must be sampled themselves, not interpolated, and some between 0.80 and 0.92
# um, in every lens that has none of its own (``known_lenses.REQUIRED_BY_LENS``)
REQUIRED_UM = [0.78, 0.80, 0.92, 0.94, 0.95, 1.04, 1.05]
BETWEEN_UM = [0.84, 0.86, 0.88]
# The band that ``known_lenses.RANGES`` describes; any others are in ``EXTRA_BANDS``
INFRARED = "infrared"
# The shortest wavelength asked of Zemax in a band is tried and, if the black box refuses it,
# the shortest that works (found in steps of this) is used instead
FALLBACK_STEP_UM = 0.005
NOTICES: list[str] = []  # fall-backs taken, printed again at the end of the run
FIRST_INFRARED_UM = 0.80  # a fall-back that ends here or beyond has found no visible wavelength
ZEMAX_MOST_WAVELENGTHS = 24
# The reference rays and operands, at the file's own pupil and fields
QUADRATURE_RINGS = 6
QUADRATURE_ARMS = 6
GRID_POINTS = 41  # across the pupil
RANGE_FIT_RAYS = 25_000
RANGE_TEST_RAYS = 5_000
CHUNK = 20_000
RANDOM_SEED = 26  # so that a rerun traces the same rays
# Zemax against itself: these were met to about 1e-14 mm in the probe
CHECK_TOLERANCE_MM = 1e-9
# The files of one run; only these are moved aside when a new run replaces them
RUN_FILES = ("samples.npz", "info.json", "info_failed.json")

RAY_KEYS = ["x", "y", "z", "l", "m", "n"]


def random_rays(generator: np.random.Generator, count: int) -> np.ndarray:
    """Rays ``(hx, hy, px, py)``, uniform over the unit disc of fields and that of the pupil."""
    radius = np.sqrt(generator.random((count, 2)))
    angle = 2.0 * math.pi * generator.random((count, 2))
    x, y = radius * np.cos(angle), radius * np.sin(angle)
    return np.column_stack([x[:, 0], y[:, 0], x[:, 1], y[:, 1]])


def trace_samples(probe: Probe, rays: np.ndarray, after: int, wave: int) -> dict[str, np.ndarray]:
    """Where each ray is at surface 1 and at ``after``, and the optical path between them.

    Rays that Zemax could not trace have a non-zero ``error`` and NaN numbers. A ray that a
    surface aperture vignetted keeps error 0 and its numbers, with that surface's number as
    ``vignette``; ``fit_blackbox.zemax_blocked`` counts both as blocked. ``error_at_stop`` is the
    error Zemax gave already at surface 1: such a ray was never launched, so the lens did not
    stop it.
    """
    starts, ends = [], []
    for first in range(0, len(rays), CHUNK):
        chunk = [tuple(float(v) for v in ray) for ray in rays[first : first + CHUNK]]
        starts += probe.trace(chunk, 1, wave)
        ends += probe.trace(chunk, after, wave)

    error = np.array([a["error"] or b["error"] for a, b in zip(starts, ends)], dtype=np.int32)

    def column(results: list[dict[str, Any]], key: str) -> np.ndarray:
        values = np.array([np.nan if r[key] is None else r[key] for r in results], dtype=float)
        values[error != 0] = np.nan
        return values

    return {
        "normalised": rays,
        "input": np.column_stack([column(starts, key) for key in RAY_KEYS]),
        "output": np.column_stack([column(ends, key) for key in RAY_KEYS]),
        "path_mm": column(ends, "opd"),
        "error": error,
        "error_at_stop": np.array([a["error"] for a in starts], dtype=np.int32),
        "vignette": np.array([b["vignette"] for b in ends], dtype=np.int32),
    }


def blocked_by_code(sampled: dict[str, np.ndarray]) -> dict[str, int]:
    """How many of the sampled rays did not get through, by the codes Zemax gave them.

    In every lens sampled in December 2026 each such ray had error 6 and vignetting 0, also the
    ones the lens's rim plainly stops. Another code at a wider field would mean another cause,
    such as a ray that Zemax cannot trace; each ray's own codes are in ``samples.npz``.
    """
    codes = zip(sampled["error"].tolist(), sampled["vignette"].tolist(), strict=True)
    counts = Counter(code for code in codes if code != (0, 0))
    named = {f"error {e}, vignetting {v}": count for (e, v), count in counts.most_common()}
    never_launched = int((sampled["error_at_stop"] != 0).sum())
    return named | ({"of these, not launched": never_launched} if never_launched else {})


def check_samples(probe: Probe, rays: np.ndarray, box: int, wave: int) -> dict[str, Any]:
    """Compare a few sampled rays with Zemax's other two ways of getting the same numbers."""
    after = box + 1
    sampled = trace_samples(probe, rays, after, wave)
    good = np.flatnonzero(sampled["error"] == 0)
    if len(good) < 5:
        raise RuntimeError(f"only {len(good)} of {len(rays)} check rays were traced")

    # From position and direction, in the axes of the surface before the box. Where that is not
    # surface 1, the ray is first carried there by Zemax itself.
    launched = [tuple(float(v) for v in sampled["input"][i]) for i in good]
    direct = probe.trace(launched, after, wave, from_surface=1)
    position = max(
        abs(result[key] - sampled["output"][i][RAY_KEYS.index(key)])
        for i, result in zip(good, direct)
        for key in ("x", "y", "l", "m")
    )

    # OPTH is measured from the plane wavefront through the origin of surface 1, the batch
    # trace from the ray's own point there: they differ by direction . point
    path = 0.0
    for i in good:
        start = sampled["input"][i]
        wavefront_mm = float(np.dot(start[3:], start[:3]))
        operand = probe.operand("OPTH", after, wave, *(float(v) for v in rays[i]))
        path = max(path, abs(operand - wavefront_mm - sampled["path_mm"][i]))

    result = {
        "rays_checked": int(len(good)),
        "largest_position_or_direction_difference": float(position),
        "largest_path_difference_mm": float(path),
    }
    if not (position < CHECK_TOLERANCE_MM and path < CHECK_TOLERANCE_MM):
        raise RuntimeError(f"the sampled rays do not agree with Zemax's other numbers: {result}")
    return result


def set_stop_radius(zos: Any, probe: Probe, radius_mm: float) -> None:
    """Make the stop (surface 1) ``radius_mm`` in semi-diameter, as wide an aperture as that.

    For "Float By Stop Size" the stop is the entrance pupil, so its semi-diameter is the pupil's;
    a clear aperture on the stop would also block every ray beyond the file's own pupil, so it is
    made circular and as large. Everything is read back.
    """
    surface = probe.oss.LDE.GetSurfaceAt(STOP_SURFACE)
    # A file may give the stop a mechanical semi-diameter (Cousa's is 10 mm). A clear
    # semi-diameter beyond it makes Zemax call the system invalid ("Invalid mechanical
    # semi-diameter value") and trace every ray as zeros, so the mount is widened first.
    if float(surface.MechanicalSemiDiameter) < radius_mm:
        surface.MechanicalSemiDiameterCell.MakeSolveFixed()
        surface.MechanicalSemiDiameter = radius_mm
    surface.SemiDiameterCell.MakeSolveFixed()
    surface.SemiDiameter = radius_mm
    circular = zos.ZOSAPI.Editors.LDE.SurfaceApertureTypes.CircularAperture
    wanted = surface.ApertureData.CreateApertureTypeSettings(circular)
    wanted._S_CircularAperture.MaximumRadius = radius_mm  # noqa: SLF001
    surface.ApertureData.ChangeApertureTypeSettings(wanted)
    probe.oss.update_status()
    held = surface.ApertureData.CurrentTypeSettings._S_CircularAperture  # noqa: SLF001
    if (
        str(surface.ApertureData.CurrentType) != "CircularAperture"
        or abs(float(surface.SemiDiameter) - radius_mm) > 1e-9
        or abs(float(held.MaximumRadius) - radius_mm) > 1e-9
        or float(surface.MechanicalSemiDiameter) < radius_mm - 1e-9
    ):
        raise RuntimeError(f"the stop did not take a radius of {radius_mm} mm")
    status = str(probe.oss.update_status() or "Okay")
    if status.strip().lower() != "okay":
        raise RuntimeError(f"after the stop was widened to {radius_mm} mm, Zemax says: {status}")


def widen(probe: Probe, settings: dict[str, Any], name: str = "") -> dict[str, float]:
    """Enlarge the entrance pupil and the largest field to the domain to be sampled.

    How far is said by ``sampling_domain.sampling_request``, by the lens's ``name``.
    """
    if "Angle" not in str(settings["field_type"]):
        raise RuntimeError(f"expected field angles, not {settings['field_type']}")
    asked = sampling_request(name)
    own_radius_mm = entrance_pupil_radius_mm(settings, read_surfaces(probe))
    radius_mm = own_radius_mm + asked["pupil_margin_mm"]
    own_largest_deg = max(math.hypot(f["x"], f["y"]) for f in settings["fields"])
    largest_deg = own_largest_deg * asked["field_factor"]
    if asked["field_at_least_deg"]:
        largest_deg = max(largest_deg, asked["field_at_least_deg"])
    data = probe.oss.SystemData
    if str(settings["aperture_type"]) == FLOAT_BY_STOP_SIZE:
        set_stop_radius(probe.zos, probe, radius_mm)
    else:
        data.Aperture.ApertureValue = 2.0 * radius_mm
    last = data.Fields.GetField(data.Fields.NumberOfFields)
    last.X, last.Y = 0.0, largest_deg
    return {"pupil_radius_mm": radius_mm, "largest_field_deg": largest_deg}


def check_traceable(probe: Probe, stage: str) -> None:
    """Trace the on-axis chief ray and a pupil-edge ray to the stop at the first wavelength;
    stop, naming ``stage`` (what was just changed), if Zemax cannot trace the system or gives
    a ray with no direction. Every value Zemax gave is in the message."""
    rays = [(0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)]
    try:
        traced = probe.trace(rays, STOP_SURFACE, 1)
    except RuntimeError as error:
        raise RuntimeError(f"{stage}: {error}") from error
    if any(not result.get("n") for result in traced):
        raise RuntimeError(
            f"{stage}: Zemax gives a ray with no direction at the stop (surface {STOP_SURFACE}); "
            f"rays {rays}, results {traced}; system status: {probe.status()}"
        )


def check_domain(probe: Probe, domain: dict[str, float], wave: int = 1, waves: int = 1) -> None:
    """Check that Zemax launches rays where the widened domain says: the pupil's edge at the
    stop's radius, and the largest field at its angle. A fit that finds the rays elsewhere
    (``fit_blackbox.fit_wavelength``) has been made from the wrong samples, so stop first.

    The four check rays are first traced at every wavelength (1 to ``waves``): a ray Zemax
    does not trace comes back as zeros, so its error and vignetting codes are reported, with the
    wavelengths at which it fails, instead of being read as a position.

    Raises
    ------
    RuntimeError
        If Zemax does not trace a check ray, or a ray is more than ``CHECK_TOLERANCE_MM`` (or in
        direction, the same number) away.
    """
    rays = [
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, -1.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
    ]
    failures = []
    for number in range(1, max(waves, wave) + 1):
        for ray, result in zip(rays, probe.trace(rays, STOP_SURFACE, number), strict=True):
            if result.get("error") or result.get("vignette") or not result.get("n"):
                failures.append(f"wavelength {number}, (hx, hy, px, py) = {ray}: {result}")
    if failures:
        raise RuntimeError(
            f"after widening to {domain}, Zemax does not trace these rays to the stop "
            f"(surface {STOP_SURFACE}); system status: {probe.status()}; "
            + "; ".join(failures[:8])
            + (f"; and {len(failures) - 8} more" if len(failures) > 8 else "")
        )
    traced = probe.trace(rays, STOP_SURFACE, wave)
    radius, tangent = domain["pupil_radius_mm"], math.tan(math.radians(domain["largest_field_deg"]))
    wanted = [
        ("x", traced[0]["x"], radius),
        ("y", traced[1]["y"], -radius),
        ("m / n", traced[2]["m"] / traced[2]["n"], tangent),
        ("m / n", traced[3]["m"] / traced[3]["n"], -tangent),
    ]
    for name, found, expected in wanted:
        if abs(found - expected) > CHECK_TOLERANCE_MM:
            raise RuntimeError(
                f"after widening, Zemax launches {name} = {found} where {expected} was wanted: "
                f"{domain}"
            )


def band_names(name: str) -> list[str]:
    """The bands ``--range`` samples a lens in: ``INFRARED`` (the lens's ``RANGES`` entry) first,
    then any in ``EXTRA_BANDS``. A lens with no extra band has the one, and no folder for it."""
    found = [part for part in EXTRA_BANDS if part.lower() in name.lower()]
    return [INFRARED, *EXTRA_BANDS[found[0]]] if found else [INFRARED]


def range_wavelengths(name: str, authored: list[float], band: str = INFRARED) -> list[float]:
    """The wavelengths to sample with ``--range``, in um, ascending.

    For an ``EXTRA_BANDS`` band, its list. Otherwise: the file's own and ``REQUIRED_UM`` always
    (the lens's own, ``REQUIRED_BY_LENS``, if it has one); then ``BETWEEN_UM``
    (``BETWEEN_BY_LENS``) and wavelengths spread over the lens's range, crowding towards its ends
    (Chebyshev points in 1 / wavelength, which suits interpolation by a polynomial), where there
    is none within 4 nm already.
    """
    extra = [part for part in EXTRA_BANDS if part.lower() in name.lower()]
    if band != INFRARED:
        if not extra or band not in EXTRA_BANDS[extra[0]]:
            raise RuntimeError(
                f"{name} has no band {band!r}. Leave out --band to sample all of its bands."
            )
        listed = sorted(EXTRA_BANDS[extra[0]][band])
        if len(listed) > ZEMAX_MOST_WAVELENGTHS:
            raise RuntimeError(f"{len(listed)} wavelengths are more than Zemax holds")
        return listed
    found = [part for part in RANGES if part.lower() in name.lower()]
    if len(found) != 1:
        raise RuntimeError(
            f"no wavelength range is given for {name}. Leave out --range to sample the file's "
            "own wavelengths, or give --name if the lens is one of those in known_lenses.py."
        )
    shortest, longest, count = RANGES[found[0]]
    required = REQUIRED_BY_LENS.get(found[0], REQUIRED_UM)
    between = BETWEEN_BY_LENS.get(found[0], BETWEEN_UM)
    middle, half = (1 / shortest + 1 / longest) / 2, (1 / shortest - 1 / longest) / 2
    spread = [1 / (middle + half * math.cos(math.pi * k / (count - 1))) for k in range(count)]
    wavelengths: list[float] = []
    for um in [*authored, *required]:
        if all(abs(um - other) > 1e-6 for other in wavelengths):
            wavelengths.append(um)
    for um in [*spread, *between]:
        if all(abs(um - other) > 0.004 for other in wavelengths):
            wavelengths.append(round(um, 6))
    if len(wavelengths) > ZEMAX_MOST_WAVELENGTHS:
        raise RuntimeError(f"{len(wavelengths)} wavelengths are more than Zemax holds")
    return sorted(wavelengths)


def refused_wavelengths(probe: Probe, box: int, wavelengths_um: list[float]) -> list[float]:
    """Which of ``wavelengths_um`` the black box refuses: Zemax gives an error (or no direction)
    for a ray at the box's output. The wavelengths are set in the system, one wavelength number
    each, so there are at most ``ZEMAX_MOST_WAVELENGTHS`` of them."""
    set_wavelengths(probe, wavelengths_um)
    rays = [(0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.9), (0.0, 0.9, 0.9, 0.0), (0.0, 0.9, -0.9, 0.0)]
    refused = []
    for number, um in enumerate(wavelengths_um, start=1):
        traced = probe.trace(rays, box + 1, number)
        if any(result.get("error") or not result.get("n") for result in traced):
            refused.append(um)
    return refused


def shortest_working_um(probe: Probe, box: int, shortest_um: float, longest_um: float) -> float:
    """The shortest wavelength from ``shortest_um`` to ``longest_um`` (in steps of
    ``FALLBACK_STEP_UM``) from which the black box works at every longer step.

    Raises
    ------
    RuntimeError
        If the box refuses a wavelength above one it takes (it would need more than a shorter
        limit), or refuses every wavelength.
    """
    steps = int(round((longest_um - shortest_um) / FALLBACK_STEP_UM))
    scan = [round(shortest_um + k * FALLBACK_STEP_UM, 6) for k in range(steps + 1)]
    refused = [um for um in scan if refused_wavelengths(probe, box, [um])]
    if not refused:
        return scan[0]
    if len(refused) == len(scan):
        raise RuntimeError(
            f"Zemax's black box refuses every wavelength from {scan[0]:g} to {scan[-1]:g} um: "
            "nothing in the visible can be sampled. Send this message (do not change anything "
            "in OpticStudio)."
        )
    if len(refused) != scan.index(refused[-1]) + 1:
        raise RuntimeError(
            "the black box refuses wavelengths that are not only the shortest ones: "
            f"{', '.join(f'{um:g}' for um in refused[:12])}"
            f"{' ...' if len(refused) > 12 else ''} um. Send this message (do not change "
            "anything in OpticStudio)."
        )
    return scan[len(refused)]


def fall_back_to_working(
    probe: Probe, box: int, wavelengths_um: list[float], first_infrared_um: float
) -> tuple[list[float], dict[str, Any] | None]:
    """``wavelengths_um`` with those the black box refuses removed from the short end.

    Returns the wavelengths to sample (every one traced, the shortest the shortest that works
    among steps of ``FALLBACK_STEP_UM``), and what was done (None if the box refused none). It
    is a scripted fall-back: the glass data behind a maker's black box may not reach the shortest
    wavelength asked, and nothing is ever to be set in OpticStudio by hand.

    Raises
    ------
    RuntimeError
        If the box works only from ``first_infrared_um`` (no visible wavelength), or refuses a
        wavelength in the middle of the list.
    """
    if not refused_wavelengths(probe, box, wavelengths_um):
        return wavelengths_um, None
    # With one wavelength out of its range in the table the box gave an error at every wavelength
    # (Cousa, visible: all 16 were reported refused, and all were traced once 0.40 was dropped),
    # so the wavelengths it refuses are those it refuses on their own.
    refused = [um for um in wavelengths_um if refused_wavelengths(probe, box, [um])]
    if not refused:
        raise RuntimeError(
            "Zemax's black box gives an error for the wavelengths set together but for none of "
            "them alone. Send this message (do not change anything in OpticStudio)."
        )
    shortest = shortest_working_um(probe, box, wavelengths_um[0], wavelengths_um[-1])
    if shortest >= first_infrared_um:
        raise RuntimeError(
            f"Zemax's black box refuses {', '.join(f'{um:g}' for um in refused)} um, and works "
            f"only from {shortest:g} um, which is no further than the infrared ({first_infrared_um:g} "
            "um): nothing in the visible can be sampled. Send this message (do not change anything "
            "in OpticStudio)."
        )
    kept = [um for um in wavelengths_um if um > shortest + 1e-9]
    used = sorted({shortest, *kept})
    still = refused_wavelengths(probe, box, used)
    if still:
        raise RuntimeError(f"the box still refuses {still} um from {shortest:g} um")
    done = {
        "asked_shortest_um": wavelengths_um[0],
        "used_shortest_um": shortest,
        "refused_um": refused,
        "dropped_um": [um for um in wavelengths_um if um not in used],
    }
    notice = (
        f"WARNING: Zemax's black box refuses {', '.join(f'{um:g}' for um in refused)} um. "
        f"Sampled from {shortest:g} um instead, the shortest that works (steps of "
        f"{FALLBACK_STEP_UM:g} um); {len(done['dropped_um'])} shorter wavelengths were dropped. "
        "Nothing to do by hand: send back the whole output."
    )
    print(f"  {notice}")
    NOTICES.append(notice)
    return used, done


def reference_pupil() -> np.ndarray:
    """Pupil points (n, 2): a Gaussian quadrature (rings and arms) and then a square grid."""
    nodes = np.polynomial.legendre.leggauss(QUADRATURE_RINGS)[0]
    radius = np.sqrt((nodes + 1) / 2)
    angle = (np.arange(QUADRATURE_ARMS) + 0.5) * 2 * math.pi / QUADRATURE_ARMS
    quadrature = np.column_stack(
        [np.outer(radius, np.cos(angle)).ravel(), np.outer(radius, np.sin(angle)).ravel()]
    )
    axis = np.linspace(-1.0, 1.0, GRID_POINTS)
    grid = np.array([(x, y) for x in axis for y in axis if x * x + y * y <= 1.0])
    return np.vstack([quadrature, grid])


def wide_field_angles(
    probe: Probe, settings: dict[str, Any], points: list[tuple[float, float]]
) -> list[dict[str, float]]:
    """The angles (degrees, ``x`` and ``y``) of a lens's wide fields (points in the file's own
    field unit, degrees or mm of image height), read from Zemax's chief rays at the stop. To be
    asked before heights are replaced by angles (``fields_as_angles``).

    Raises
    ------
    RuntimeError
        If a chief ray is not traced, or the file's fields are angles and Zemax does not launch
        the one asked for.
    """
    largest = max(math.hypot(f["x"], f["y"]) for f in settings["fields"])
    chief_rays = [(x / largest, y / largest, 0.0, 0.0) for x, y in points]
    traced = probe.trace(chief_rays, STOP_SURFACE, settings["primary_wavelength"])
    if any(ray["error"] or not ray["n"] for ray in traced):
        raise RuntimeError(f"wide_fields: a chief ray was not traced: {points}, {traced}")
    angles = [
        {axis: math.degrees(math.atan2(ray[cosine], ray["n"])) for axis, cosine in ("xl", "ym")}
        for ray in traced
    ]
    if "Angle" in str(settings["field_type"]):
        for (x, y), found in zip(points, angles, strict=True):
            if max(abs(found["x"] - x), abs(found["y"] - y)) > 1e-9:
                raise RuntimeError(f"wide_fields: asked for ({x}, {y}) deg, launched {found}")
    return angles


def reference(
    probe: Probe,
    settings: dict[str, Any],
    wavelengths_um: list[float],
    to_surface: int,
    wide_fields: list[dict[str, float]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, np.ndarray]]:
    """Zemax's own numbers for the file as it is: what a surrogate is to be validated against.

    For each wavelength and file field: rays of ``reference_pupil`` traced to ``to_surface``, with
    Zemax's OPD, and the RMS spot and wavefront operands (at the image).

    ``to_surface`` is the surface at the end of the air gap behind the box's output plane
    (``box + 2``): the file's image for the Thorlabs boxes, where the fit's air propagation
    (``fit_blackbox.reference_check``) lands, and the front of Cousa's coverslip, where the glass
    and water that follow are not the surrogate's business.

    With ``wide_fields`` (degrees) the rays are of those fields instead, which the file does not
    have, and the arrays are called ``reference_wide_w...``: they test the part of the domain
    beyond the file's largest field.
    """
    kind = "reference" if wide_fields is None else "reference_wide"
    fields = settings["fields"] if wide_fields is None else wide_fields
    image = to_surface
    largest = max(math.hypot(f["x"], f["y"]) for f in settings["fields"])
    pupil = reference_pupil()
    rows, arrays = [], {}
    for wave, um in enumerate(wavelengths_um, start=1):
        for number, field in enumerate(fields, start=1):
            hx, hy = field["x"] / largest, field["y"] / largest
            rays = [(hx, hy, float(px), float(py)) for px, py in pupil]
            traced = probe.trace(rays, image, wave)
            prefix = f"{kind}_w{wave}_f{number}_"
            for key in (*RAY_KEYS, "opd", "error", "vignette"):
                arrays[prefix + key] = np.array(
                    [np.nan if r[key] is None else r[key] for r in traced], dtype=float
                )
            row = {"wavelength": wave, "um": um, "field": number, "hx": hx, "hy": hy}
            for name in ("RSCE", "RWCE", "RSCH", "RWCH"):
                row[name] = probe.operand(name, QUADRATURE_RINGS, wave, hx, hy)
            rows.append(row)
    arrays["reference_pupil"] = pupil
    return rows, arrays


def set_wavelengths(probe: Probe, wavelengths_um: list[float]) -> None:
    """Give the system exactly these wavelengths."""
    held = probe.oss.SystemData.Wavelengths
    while held.NumberOfWavelengths < len(wavelengths_um):
        held.AddWavelength(wavelengths_um[0], 1.0)
    while held.NumberOfWavelengths > len(wavelengths_um):
        held.RemoveWavelength(held.NumberOfWavelengths)
    for number, um in enumerate(wavelengths_um, start=1):
        held.GetWavelength(number).Wavelength = um


def traced_message(wavelength_um: float, entry: dict[str, Any], counts: dict[str, int]) -> str:
    """One line saying how many of the rays drawn at a wavelength Zemax traced (and so are in
    the samples); the rest are outside the rays the black box accepts and are left out."""
    parts = [
        f"{entry[f'{name}_rays_traced']} of {count} {name} rays "
        f"({100 * entry[f'{name}_rays_traced'] / count:.0f} %)"
        for name, count in counts.items()
    ]
    codes = entry.get("fit_rays_blocked_by_code")
    if codes:
        listed = "; ".join(f"{name}: {count}" for name, count in codes.items())
        parts[-1] += f" (fit rays not traced, by Zemax's codes: {listed})"
    return f"{wavelength_um:g} um: traced {' and '.join(parts)}; the rest are outside the box's accepted rays"


def sample_system(
    probe: Probe,
    output: Path,
    name_of_lens: str,
    over_range: bool,
    band: str = INFRARED,
    field_angles: list[float] | None = None,
    wide_fields: list[tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """Check, then sample, the loaded system at each wavelength.

    With ``over_range`` the wavelengths are those of the lens's ``band`` (``range_wavelengths``);
    a black box that refuses the shortest ones of a band is sampled from the shortest it takes
    (``fall_back_to_working``), which is written to ``info.json`` as ``wavelength_fall_back``.
    ``wide_fields`` are the lens's (``known_lenses.WIDE_FIELDS``), in the file's own field unit.
    """
    settings_as_authored = read_settings(probe)
    unfolded = unfold_before_box(probe)
    if field_angles:
        set_field_angles(probe, field_angles)
    wide_angles: list[dict[str, float]] = []
    if wide_fields:
        wide_angles = wide_field_angles(probe, read_settings(probe), wide_fields)
    field_angles_deg = field_angles or fields_as_angles(probe)
    surfaces = read_surfaces(probe)
    settings = read_settings(probe)
    box = box_surface(surfaces)
    first = surfaces[1]
    if not first["is_stop"] or box < 2:
        raise RuntimeError("expected a stop on surface 1, in front of the box")
    info: dict[str, Any] = {
        "surfaces": surfaces,
        "settings_as_authored": settings_as_authored,
        "unfolded_before_box": unfolded,
        "field_angles_deg": field_angles_deg,  # None where the file gives angles itself
        "sampling_request": sampling_request(name_of_lens),
        "operands": {name: probe.operand(name) for name in OPERANDS},
        "box_surface": box,
        "output_surface": box + 1,
        "random_seed": RANDOM_SEED,
        "columns": {"input, output": RAY_KEYS, "normalised": ["hx", "hy", "px", "py"]},
        "path_mm": "optical path from the ray's point on surface 1 to the output surface",
        "band": band,
        "wavelengths": [],
    }
    wavelengths_um = settings["wavelengths_um"]
    counts = {"fit": FIT_RAYS, "test": TEST_RAYS}
    check_traceable(probe, "the lens file as loaded")
    if over_range:
        wavelengths_um = range_wavelengths(name_of_lens, wavelengths_um, band)
        counts = {"fit": RANGE_FIT_RAYS, "test": RANGE_TEST_RAYS}
        if band != INFRARED:
            wavelengths_um, fall_back = fall_back_to_working(
                probe, box, wavelengths_um, FIRST_INFRARED_UM
            )
            if fall_back:
                info["wavelength_fall_back"] = fall_back
        set_wavelengths(probe, wavelengths_um)
        check_traceable(probe, f"after setting the sampling wavelengths {wavelengths_um} um")
    rays_factor = info["sampling_request"]["rays_factor"]
    counts = {name: round(count * rays_factor) for name, count in counts.items()}
    # Before the pupil and fields are widened: the file's own
    if box + 2 >= len(surfaces):
        raise RuntimeError(f"expected a surface behind the box's output plane, not {surfaces[-1]}")
    reference_rows, reference_arrays = reference(probe, settings, wavelengths_um, box + 2)
    info["reference"] = reference_rows
    if wide_angles:
        info["reference_wide"], wide_arrays = reference(
            probe, settings, wavelengths_um, box + 2, wide_angles
        )
        reference_arrays |= wide_arrays
    info["domain"] = widen(probe, settings, name_of_lens)
    check_traceable(probe, f"after widening the pupil and field to {info['domain']}")
    check_domain(probe, info["domain"], waves=len(wavelengths_um))

    generator = np.random.default_rng(RANDOM_SEED)
    arrays: dict[str, np.ndarray] = dict(reference_arrays)
    # The same rays at every wavelength, so that a fit's own error varies smoothly with it
    drawn = {name: random_rays(generator, count) for name, count in counts.items()}
    # Small fields and pupil points for the check, so that most of its rays are traced. Every
    # wavelength is checked before any is sampled: a box that refuses one (the end of its range)
    # is found in seconds, not after the others have been sampled.
    checks = {
        wave: check_samples(probe, 0.6 * random_rays(generator, CHECK_RAYS), box, wave)
        for wave in range(1, len(wavelengths_um) + 1)
    }
    for wave, wavelength_um in enumerate(wavelengths_um, start=1):
        entry = {"number": wave, "um": wavelength_um, "check": checks[wave]}
        for name, rays in drawn.items():
            sampled = trace_samples(probe, rays, box + 1, wave)
            entry[f"{name}_rays_traced"] = int((sampled["error"] == 0).sum())
            entry[f"{name}_rays_blocked_by_code"] = blocked_by_code(sampled)
            arrays.update({f"w{wave}_{name}_{key}": value for key, value in sampled.items()})
        info["wavelengths"].append(entry)
        print(f"    {traced_message(wavelength_um, entry, counts)}")
    np.savez_compressed(output / "samples.npz", **arrays)
    return info


def keep_run(output: Path, relative: Path, new: Path, worked: bool) -> None:
    """Put a finished run's files (in the folder ``new``) in ``output / relative``.

    Samples that are there already are kept: a run that worked first moves them to
    ``output/superseded/<band, or "run">_<their date>/``. A run that failed leaves them where
    they are and adds only its own record, as ``info_failed.json``.
    """
    destination = output / relative
    if (destination / "samples.npz").exists():
        if not worked:
            shutil.copyfile(new / "info.json", destination / "info_failed.json")
            print(f"    the earlier samples are left as they were in {destination}")
            return
        made = datetime.date.fromtimestamp((destination / "samples.npz").stat().st_mtime)
        parent = output / "superseded"
        stem = f"{relative.name or 'run'}_{made.isoformat()}"
        name, number = stem, 1
        while (parent / name).exists():
            number += 1
            name = f"{stem}_{number}"
        (parent / name).mkdir(parents=True)
        # Only the run's own files: the folder also holds probe.json and the folders of bands
        for path in [destination / file_name for file_name in RUN_FILES]:
            if path.is_file():
                path.rename(parent / name / path.name)
        print(f"    the earlier samples are now in {parent / name}")
    destination.mkdir(parents=True, exist_ok=True)
    for path in new.iterdir():
        shutil.copyfile(path, destination / path.name)


def sample_lens(
    zos: Any,
    oss: Any,
    maker_file: Path,
    output: Path,
    name: str,
    over_range: bool,
    only_band: str | None = None,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> bool:
    """Open a maker's file and sample its box into ``output``; return whether it worked.

    A lens with ``EXTRA_BANDS`` is sampled over a range in one run per band (the file opened
    afresh for each, as sampling changes the system), each in ``output/<band>/``; with
    ``only_band``, that band only.
    """
    known_as = lookup_name(name, maker_file)
    probe = Probe(zos, oss)
    names = band_names(known_as) if over_range else [INFRARED]
    if only_band:
        names = [only_band]
    banded = over_range and len(band_names(known_as)) > 1
    worked = True
    for band in names:
        if banded:
            print(f"  band {band}")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            new = Path(temporary)
            information: dict[str, Any] = {"name": name, "opticstudio": str(zos.version)}
            information["archive"] = maker_file.name
            try:
                information.update(
                    sample_opened_lens(
                        zos,
                        oss,
                        probe,
                        maker_file,
                        new,
                        known_as,
                        over_range,
                        band,
                        black_box,
                        lens_file_name,
                    )  # fmt: skip
                )
            except Exception:  # noqa: BLE001  (OpticStudio raises .NET exceptions of many kinds)
                information["failed"] = traceback.format_exc()
                print(information["failed"])
            (new / "info.json").write_text(json.dumps(information, indent=1), encoding="utf-8")
            band_worked = "failed" not in information
            keep_run(output, Path(band) if banded else Path(), new, band_worked)
        worked = worked and band_worked
    return worked


def sample_opened_lens(
    zos: Any,
    oss: Any,
    probe: Probe,
    maker_file: Path,
    new: Path,
    name: str,
    over_range: bool,
    band: str,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> dict[str, Any]:
    """Open a maker's file afresh and sample one band into the folder ``new``; return what goes
    in ``info.json``."""
    information: dict[str, Any] = {}
    with opened_lens_file(zos, oss, maker_file, black_box, lens_file_name) as (source, record):
        information["vendor_files"] = record
        load_lens_file(probe, source)
        plan = of_lens(REPLACED_GLASS, name)
        if plan:
            information["replaced_glass"] = zemax_replaced_glass.replace_glass(zos, probe.oss, plan)
        information.update(
            sample_system(
                probe,
                new,
                name,
                over_range,
                band,
                of_lens(UNFOLDED_FIELD_ANGLES_DEG, name),
                of_lens(WIDE_FIELDS, name),
            )  # fmt: skip
        )
    return information


def lookup_name(name: str, maker_file: Path) -> str:
    """What the lens is looked up by in ``known_lenses``: its name and its file's."""
    return " ".join(dict.fromkeys([name, maker_file.stem]))


def run(
    maker_file: Path,
    output: Path,
    name: str | None = None,
    over_range: bool = False,
    band: str | None = None,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> int:
    """Probe and sample one maker's file (the ``sample`` command); return the exit status.

    Raises
    ------
    ValueError
        If the maker's file or its black box cannot be used, or ``band`` is given without
        ``over_range``.
    RuntimeError
        If this is not Windows, or ZOSPy is not installed.
    """
    if not maker_file.is_file():
        raise ValueError(f"there is no file {maker_file}. Give the path to the maker's Zemax file.")
    if not is_archive(maker_file):
        black_box_beside(maker_file, black_box)  # stop now if it is not there
    if band and not over_range:
        raise ValueError("--band only goes with --range: add --range.")
    name = name or maker_file.stem
    if over_range:  # stop now, not after OpticStudio has been started
        range_wavelengths(lookup_name(name, maker_file), [], band or INFRARED)
    if sys.platform != "win32":
        raise RuntimeError(
            "sampling needs OpticStudio, which runs on Windows only: run this command on the PC "
            "that has it. The fit can then be made on any computer."
        )
    try:
        import zospy
    except ImportError as error:
        raise RuntimeError(
            'ZOSPy, which talks to OpticStudio, is not installed: run pip install ".[zemax]" in '
            "this repository's folder."
        ) from error

    zos = zospy.ZOS()
    oss = zos.connect("standalone")
    print(maker_file.name)
    output.mkdir(parents=True, exist_ok=True)
    failed_steps = probe_lens(zos, oss, maker_file, name, output, black_box, lens_file_name)
    if failed_steps:
        print(f"  {failed_steps} steps of the probe failed: see {output / 'probe.json'}")
    worked = sample_lens(
        zos, oss, maker_file, output, name, over_range, band, black_box, lens_file_name
    )
    for notice in NOTICES:
        print(notice)
    if not worked:
        print(f"FAILED: {name} was not sampled. The reason is above and in info.json.")
        return 1
    print(f"Sampled. Results in {output}\nNext: whitebox-maker fit {output} <fit file>.json")
    return 0
