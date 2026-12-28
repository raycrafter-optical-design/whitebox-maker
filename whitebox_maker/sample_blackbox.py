"""Sample rays through a maker's black box, for fitting a ray-transfer surrogate (evaluation#26).

This needs OpticStudio, so Windows::

    whitebox-maker sample <maker's file> <output folder>
    whitebox-maker sample <maker's file> <output folder> --plan-only   # say what would be done

The maker's file is a Zemax archive (``.zar``), or a lens file with its black box beside it
(``zemax_archive.opened_lens_file``). Samples already in the output folder are never lost
(``keep_run``): they are moved to its ``superseded/`` once the new run has worked.

First the lens is planned (``plan_lens``): the file is put into the shape that is needed
(``prepare_box``), a few rays are traced to see where the lens stops light and which wavelengths
its box takes, and ``sampling_plan`` chooses the wavelengths, field, beam and number of rays. The
plan is printed, and kept in ``plan.json`` and in ``info.json``.

Then the same rays are traced at every wavelength. More wavelengths than the 24 Zemax holds are
sampled in several runs, each in ``<output folder>/<its range>/``; ``fit_blackbox`` merges them.

Each ray starts at surface 1 (the flat stop in front of the box) and is followed to the surface
just after the box. Its position and direction at both, and the optical path between them, are
saved to ``samples.npz``, with what is needed to read it in ``info.json``.

The rays cover more than the file's own pupil and fields, so that a surrogate can be used with a
wider beam, or with the scan mirror moved. To reach them the entrance pupil and the largest field
are widened; nothing is saved over the maker's file.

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
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from whitebox_maker.prepare_box import prepare
from whitebox_maker.probe_blackbox import OPERANDS, Probe, load_lens_file, probe_lens
from whitebox_maker.pupil import FLOAT_BY_STOP_SIZE, STOP_SURFACE
from whitebox_maker.sampling_plan import (
    Asked,
    LensFile,
    Plan,
    angles_to_try_deg,
    coarse_rays,
    describe,
    make_plan,
    wavelength_bands,
)
from whitebox_maker.working_wavelengths import (
    glass_behind_box,
    notice,
    refused,
    remove_glass_behind_box,
    set_wavelengths,
    working_range,
)
from whitebox_maker.zemax_archive import black_box_beside, is_archive, opened_lens_file

CHECK_RAYS = 40
# The reference rays and operands, at the file's own pupil and fields
QUADRATURE_RINGS = 6
QUADRATURE_ARMS = 6
GRID_POINTS = 41  # across the pupil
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


def widen(probe: Probe, settings: dict[str, Any], domain: dict[str, float]) -> None:
    """Enlarge the entrance pupil and the largest field to the ``domain`` to be sampled."""
    data = probe.oss.SystemData
    if str(settings["aperture_type"]) == FLOAT_BY_STOP_SIZE:
        set_stop_radius(probe.zos, probe, domain["pupil_radius_mm"])
    else:
        data.Aperture.ApertureValue = 2.0 * domain["pupil_radius_mm"]
    last = data.Fields.GetField(data.Fields.NumberOfFields)
    last.X, last.Y = 0.0, domain["largest_field_deg"]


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

    The check rays are first traced at every wavelength (1 to ``waves``): a ray Zemax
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
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 1.0, 0.0, 1.0),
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
        ("l / n", traced[4]["l"] / traced[4]["n"], tangent),
        ("y at the largest field", traced[5]["y"], radius),
    ]
    for name, found, expected in wanted:
        if abs(found - expected) > CHECK_TOLERANCE_MM:
            raise RuntimeError(
                f"after widening, Zemax launches {name} = {found} where {expected} was wanted: "
                f"{domain}"
            )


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


def plan_lens(probe: Probe, asked: Asked) -> tuple[Plan, str]:
    """Prepare the loaded file, trace the few rays a plan needs and make it.

    The system is changed on the way: open the file again to sample it.

    Returns
    -------
    tuple
        The plan, and its description for the screen.
    """
    asked.check()
    prepared = prepare(probe)
    settings, box = prepared["settings"], prepared["box_surface"]
    check_traceable(probe, "the lens file as loaded")
    lens = LensFile(
        tuple(settings["wavelengths_um"]),
        prepared["own_pupil_radius_mm"],
        tuple(prepared["field_angles_deg"]),
    )
    angles = angles_to_try_deg(lens.largest_field_deg)
    if asked.field_deg is not None:
        angles = [angle for angle in angles if angle < asked.field_deg] + [asked.field_deg]
    disc, line = coarse_rays(lens.beam_radius_mm, angles)
    traced = probe.trace(
        [*disc, *line], box + 1, settings["primary_wavelength"], from_surface=STOP_SURFACE
    )
    passed = [not ray["error"] and not ray["vignette"] for ray in traced]

    # The wavelengths last, as trying them changes the system's own
    bands, _why = wavelength_bands(lens.wavelengths_um, asked)
    wanted = sorted({um for band in bands for um in band})
    glass = glass_behind_box(prepared["surfaces"], box)
    # The glass behind the box, too, may lack a wavelength; then it is taken out of the way
    remove_glass = bool(glass) and any(refused(probe, box, um) for um in wanted)
    if remove_glass:
        remove_glass_behind_box(probe, box)
    fall_back = working_range(probe, box, wanted, lens.wavelengths_um)

    plan = make_plan(
        lens,
        asked,
        angles,
        passed[: len(disc)],
        passed[len(disc) :],
        tuple(fall_back["used_um"]) if fall_back else None,
    )
    plan.wavelength_fall_back, plan.remove_glass_behind_box = fall_back, remove_glass

    found = []
    if prepared["unfolded_before_box"]:
        found.append("mirrors in front of the lens: taken out; the fields are the angles they give")
    elif "Angle" not in str(prepared["settings_as_authored"]["field_type"]):
        found.append("its fields are heights: the angles of the same rays are used")
    if glass:
        found.append(
            "glass behind the lens (a coverslip or specimen): it is no part of the lens and is "
            "not in the white box" + ("; it is taken out" if remove_glass else "")
        )
    text = describe(lens, plan, found)
    return plan, text + (f"\n{notice(fall_back)}" if fall_back else "")


def sample_system(probe: Probe, output: Path, plan: Plan, band: int = 0) -> dict[str, Any]:
    """Check, then sample, the loaded system at each wavelength of the plan's ``band``."""
    prepared = prepare(probe, plan.field_angles_deg)
    settings, box = prepared.pop("settings"), prepared["box_surface"]
    if plan.remove_glass_behind_box:
        remove_glass_behind_box(probe, box)
    wavelengths_um = plan.bands_um[band]
    info: dict[str, Any] = {
        **prepared,
        "field_angles_deg": plan.field_angles_deg,
        "plan": plan.as_dict(),
        "operands": {name: probe.operand(name) for name in OPERANDS},
        "output_surface": box + 1,
        "random_seed": RANDOM_SEED,
        "columns": {"input, output": RAY_KEYS, "normalised": ["hx", "hy", "px", "py"]},
        "path_mm": "optical path from the ray's point on surface 1 to the output surface",
        "band": plan.band_names[band],
        "wavelengths": [],
    }
    if plan.wavelength_fall_back:
        info["wavelength_fall_back"] = plan.wavelength_fall_back
    counts = {"fit": plan.fit_rays, "test": plan.test_rays}
    check_traceable(probe, "the lens file as loaded")
    set_wavelengths(probe, wavelengths_um)
    check_traceable(probe, f"after setting the sampling wavelengths {wavelengths_um} um")
    # Before the pupil and fields are widened: the file's own
    info["reference"], arrays = reference(probe, settings, wavelengths_um, box + 2)
    if plan.wide_fields_deg:
        info["reference_wide"], wide_arrays = reference(
            probe, settings, wavelengths_um, box + 2, plan.wide_fields_deg
        )
        arrays |= wide_arrays
    info["domain"] = plan.domain
    widen(probe, settings, plan.domain)
    check_traceable(probe, f"after widening the pupil and field to {info['domain']}")
    check_domain(probe, info["domain"], waves=len(wavelengths_um))

    generator = np.random.default_rng(RANDOM_SEED)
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


def set_aside(output: Path, relative: Path) -> None:
    """Move the run in ``output / relative`` to ``output/superseded/<band, or "run">_<date>/``."""
    folder = output / relative
    present = [folder / name for name in RUN_FILES if (folder / name).is_file()]
    made = datetime.date.fromtimestamp(present[0].stat().st_mtime)
    parent = output / "superseded"
    stem = f"{relative.name or 'run'}_{made.isoformat()}"
    name, number = stem, 1
    while (parent / name).exists():
        number += 1
        name = f"{stem}_{number}"
    (parent / name).mkdir(parents=True)
    # Only the run's own files: the folder also holds probe.json and the folders of bands
    for path in present:
        path.rename(parent / name / path.name)
    if relative != Path() and not any(folder.iterdir()):
        folder.rmdir()
    print(f"    the earlier samples are now in {parent / name}")


def keep_run(output: Path, relative: Path, new: Path, worked: bool) -> None:
    """Put a finished run's files (in the folder ``new``) in ``output / relative``.

    Samples that are there already are kept: a run that worked first moves them to
    ``output/superseded/`` (``set_aside``). A run that failed leaves them where they are and adds
    only its own record, as ``info_failed.json``.
    """
    destination = output / relative
    if (destination / "samples.npz").exists():
        if not worked:
            shutil.copyfile(new / "info.json", destination / "info_failed.json")
            print(f"    the earlier samples are left as they were in {destination}")
            return
        set_aside(output, relative)
    destination.mkdir(parents=True, exist_ok=True)
    for path in new.iterdir():
        shutil.copyfile(path, destination / path.name)


def set_aside_others(output: Path, kept: list[Path]) -> None:
    """Move every earlier run that is not one of ``kept`` out of the way of the fit, which
    merges all the runs it finds."""
    folders = [Path(path.name) for path in output.iterdir() if path.is_dir()]
    for relative in [Path(), *folders]:
        if relative not in kept and (output / relative / "info.json").is_file():
            set_aside(output, relative)


def sample_lens(
    zos: Any,
    oss: Any,
    maker_file: Path,
    output: Path,
    name: str,
    asked: Asked,
    plan_only: bool = False,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> bool:
    """Plan the sampling of a maker's file, and sample it into ``output``; return whether it
    worked.

    The file is opened afresh for the plan and for each band, as both change the system. A plan
    of several bands has each in ``output/<band>/``.
    """
    probe = Probe(zos, oss)
    about = {"name": name, "opticstudio": str(zos.version), "archive": maker_file.name}

    def with_file_open(work: Callable[[], Any]) -> tuple[Any, dict[str, Any]]:
        """What ``work`` gives with the file open, and the record of the maker's files."""
        with opened_lens_file(zos, oss, maker_file, black_box, lens_file_name) as (source, record):
            load_lens_file(probe, source)
            return work(), {"vendor_files": record}

    try:
        (plan, text), record = with_file_open(lambda: plan_lens(probe, asked))
    except Exception as error:  # noqa: BLE001  (OpticStudio raises .NET exceptions of many kinds)
        failure = about | {"failed": traceback.format_exc()}
        (output / "plan.json").write_text(json.dumps(failure, indent=1), encoding="utf-8")
        print(f"  This lens cannot be sampled: {error}\n  (details in {output / 'plan.json'})")
        return False
    written = about | record | {"plan": plan.as_dict()}
    (output / "plan.json").write_text(json.dumps(written, indent=1), encoding="utf-8")
    print(text)
    if plan_only:
        return True

    kept = [Path(folder) for folder in plan.band_names] if len(plan.bands_um) > 1 else [Path()]
    everything_worked = True
    for band, relative in enumerate(kept):
        print(f"  run {plan.band_names[band]}")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            new = Path(temporary)
            information: dict[str, Any] = dict(about)
            try:
                sampled, record = with_file_open(partial(sample_system, probe, new, plan, band))
                information |= record | sampled
            except Exception as error:  # noqa: BLE001  (as above)
                information["failed"] = traceback.format_exc()
                print(f"  This run failed: {error}\n  (details in its info file, in {output})")
            (new / "info.json").write_text(json.dumps(information, indent=1), encoding="utf-8")
            keep_run(output, relative, new, "failed" not in information)
        everything_worked = everything_worked and "failed" not in information
    if everything_worked:
        set_aside_others(output, kept)
    return everything_worked


def run(
    maker_file: Path,
    output: Path,
    name: str | None = None,
    asked: Asked = Asked(),
    plan_only: bool = False,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> int:
    """Probe and sample one maker's file (the ``sample`` command); return the exit status.

    Raises
    ------
    ValueError
        If the maker's file, its black box or a number asked for cannot be used.
    RuntimeError
        If this is not Windows, or ZOSPy is not installed.
    """
    if not maker_file.is_file():
        raise ValueError(f"there is no file {maker_file}. Give the path to the maker's Zemax file.")
    if not is_archive(maker_file):
        black_box_beside(maker_file, black_box)  # stop now if it is not there
    asked.check()
    name = name or maker_file.stem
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

    try:
        zos = zospy.ZOS()
        oss = zos.connect("standalone")
    except Exception as error:  # noqa: BLE001  (OpticStudio raises .NET exceptions of many kinds)
        raise RuntimeError(
            f"OpticStudio did not start: {error}\nIs it installed on this PC, with a licence that "
            "allows programs to use it (ZOS-API)? Close it if it is open, and try again."
        ) from error
    print(maker_file.name)
    output.mkdir(parents=True, exist_ok=True)
    failed_steps = probe_lens(zos, oss, maker_file, output, black_box, lens_file_name)
    if failed_steps:
        print(f"  {failed_steps} steps of the probe failed: see {output / 'probe.json'}")
    worked = sample_lens(
        zos, oss, maker_file, output, name, asked, plan_only, black_box, lens_file_name
    )
    if not worked:
        print(f"FAILED: {name} was not sampled. The reason is above.")
        return 1
    if plan_only:
        print(f"Nothing was sampled (--plan-only). The plan is in {output / 'plan.json'}")
        return 0
    print(f"Sampled. Results in {output}\nNext: whitebox-maker fit {output} <fit file>.json")
    return 0
