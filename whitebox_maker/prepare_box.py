"""Put a loaded black-box file into the shape ``sample_blackbox`` needs.

The sampler wants the stop on surface 1, a straight axis from there to the box, light from a far
object, an entrance pupil diameter or a stop that sets it, and fields given as angles. Makers'
files differ (``prepare``):

- Some have scan mirrors between the stop and the box, one position of them in each of the file's
  configurations. The angles at which the mirrors send the light into the box are read by tracing
  the chief ray in every configuration; they become the fields. Flat mirrors only fold the axis,
  so they are then removed and the stop put the same distance straight in front of the box.
- Some give fields as image heights. They are replaced by the angles of the chief rays that reach
  those heights, which are the same rays.
- Some give the beam in another way than by its diameter. It is replaced by the diameter that
  Zemax works out.

Only the system in memory is changed; nothing is saved. Run by the sampler.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from whitebox_maker.probe_blackbox import Probe, box_surface, read_settings, read_surfaces
from whitebox_maker.pupil import (
    ENTRANCE_PUPIL_DIAMETER,
    FLOAT_BY_STOP_SIZE,
    STOP_SURFACE,
    entrance_pupil_radius_mm,
)

# Rays compared before and after unfolding, as (hx, hy, px, py)
UNFOLD_CHECK_RAYS = [
    (0.0, 0.0, 0.0, 1.0),
    (0.0, 0.0, 0.7, 0.0),
    (0.0, 0.5, 0.0, 0.0),
    (0.0, 1.0, 0.5, 0.5),
]
UNFOLD_TOLERANCE = 1e-8  # mm, and direction cosine
SAME_ANGLE_DEG = 0.01
TOUCHING_MM = 1e-3  # a gap smaller than this between the lens and what follows is none
REST_ANGLE_DEG = 1e-3  # mirrors this close to rest are at rest; the unfolding is checked anyway
VIGNETTING_FACTORS = ("VDX", "VDY", "VCX", "VCY", "VAN")


def check_layout(surfaces: list[dict[str, Any]]) -> None:
    """Stop with a clear message at a file that cannot be sampled.

    Raises
    ------
    ValueError
        If the object is near (the light enters from the focus side), the stop is not in front of
        the box, or there is no air in front of the box or behind it.
    """
    box = box_surface(surfaces)
    stop = next(row["surface"] for row in surfaces if row["is_stop"])
    # Zemax's infinity is read as None (``probe_blackbox.plain``)
    distance = surfaces[0]["thickness"]
    if distance is not None and math.isfinite(distance) and abs(distance) < 1e9:
        raise ValueError(
            f"in this file the light starts {distance:g} mm in front of the first surface: it is "
            "for light that enters from the focus side. Many makers have a second file of the "
            "same lens for light from far away (often called 'forward'; for a tube lens, "
            "'reverse'): use that one. A lens that is made for a near object only cannot be sampled "
            "yet."
        )
    if stop > box:
        raise ValueError(
            f"in this file the stop (surface {stop}) is behind the black box (surface {box}); it "
            "has to be in front. Use the maker's file for the other direction, if there is one."
        )
    if box + 2 >= len(surfaces):
        raise ValueError(
            "the file has no surface behind the black box and its working distance: is it complete?"
        )
    only_air = (
        "A white box can only be made of a lens with air on both sides so far, so an immersion "
        "objective cannot be sampled."
    )

    def material(surface: int) -> str:
        name = str(surfaces[surface].get("material") or "").strip()
        return "" if name.upper() in ("-", "MIRROR") else name

    # Where light starts, at the stop, and just in front of the box
    for surface in sorted({*range(stop + 1), box - 1}):
        if material(surface):
            raise ValueError(
                f"the light reaches the black box through {material(surface)}, not air. {only_air}"
            )
    behind = material(box + 1)
    gap_mm = surfaces[box + 1]["thickness"]  # None is infinity
    if not behind and gap_mm is not None and abs(gap_mm) < TOUCHING_MM:
        behind = material(box + 2)  # no air gap: the liquid or glass touches the lens
    if behind:
        raise ValueError(f"the black box ends in {behind}, not in air. {only_air}")


def has_mirrors(surfaces: list[dict[str, Any]]) -> bool:
    """Whether something between the stop and the box folds or tilts the axis."""
    box = box_surface(surfaces)
    return any(
        "coordinate" in str(row["type"]).lower()
        or str(row.get("material") or "").upper() == "MIRROR"
        for row in surfaces[1:box]
    )


def angles_into_box_deg(probe: Probe) -> list[list[float]]:
    """The angle to the box's axis (degrees) of each field's chief ray just in front of the box,
    for each of the file's configurations."""
    surfaces, configurations = read_surfaces(probe), probe.oss.MCE.NumberOfConfigurations
    box = box_surface(surfaces)
    found = []
    for number in range(1, max(configurations, 1) + 1):
        if configurations > 1:
            probe.oss.MCE.SetCurrentConfiguration(number)
            probe.oss.update_status()
        settings = read_settings(probe)
        largest = max(math.hypot(f["x"], f["y"]) for f in settings["fields"]) or 1.0
        rays = [(f["x"] / largest, f["y"] / largest, 0.0, 0.0) for f in settings["fields"]]
        traced = probe.trace(rays, box - 1, settings["primary_wavelength"])
        if any(ray["error"] or not ray["n"] for ray in traced):
            raise RuntimeError(
                f"in configuration {number} a ray through the middle of the beam does not reach "
                f"the box: {traced}"
            )
        # In the axes of the surface before the box, which are the box's; after an odd number of
        # mirrors the light runs along -z
        found.append(
            [math.degrees(math.atan2(math.hypot(r["l"], r["m"]), abs(r["n"]))) for r in traced]
        )
    return found


def distinct_angles(angles_deg: Sequence[float]) -> list[float]:
    """``angles_deg`` in ascending order, without repeats."""
    kept: list[float] = []
    for angle in sorted(abs(float(angle)) for angle in angles_deg):
        if not kept or angle - kept[-1] > SAME_ANGLE_DEG:
            kept.append(angle)
    return kept


def keep_configuration(probe: Probe, number: int) -> None:
    """Make configuration ``number`` the only one."""
    editor = probe.oss.MCE
    if editor.NumberOfConfigurations < 2:
        return
    editor.SetCurrentConfiguration(number)
    for other in range(editor.NumberOfConfigurations, 0, -1):
        if other != number:
            editor.DeleteConfiguration(other)
    probe.oss.update_status()


def radial_output(probe: Probe, to_surface: int, wave: int) -> list[tuple[float, float]]:
    """Each check ray's distance from the axis and the size of its transverse direction.

    A fold mirrors the coordinates but leaves both unchanged.
    """
    results = probe.trace(UNFOLD_CHECK_RAYS, to_surface, wave)
    if any(result["error"] for result in results):
        raise RuntimeError(f"a check ray for unfolding was not traced: {results}")
    return [(math.hypot(r["x"], r["y"]), math.hypot(r["l"], r["m"])) for r in results]


def unfold_before_box(probe: Probe) -> dict[str, Any] | None:
    """Replace whatever is between the stop and the box by the same length of straight air.

    Returns what was done, with the angles at which the file's mirrors send the light into the box
    (``scan_angles_deg``), or None if the stop is already surface 1 with no mirror behind it (the
    file is left alone).

    Raises
    ------
    RuntimeError
        If the mirrors are at rest in no configuration, or the rays behind the box change.
    """
    surfaces = read_surfaces(probe)
    stop = next(row["surface"] for row in surfaces if row["is_stop"])
    box = box_surface(surfaces)
    if stop == STOP_SURFACE and not has_mirrors(surfaces):
        return None

    # A scanning file holds one mirror position per configuration, and may be saved with the
    # mirrors turned. They can be taken out only where they are at rest.
    angles = angles_into_box_deg(probe)
    at_rest = min(range(len(angles)), key=lambda index: min(angles[index]))
    if min(angles[at_rest]) > REST_ANGLE_DEG:
        raise RuntimeError(
            f"the file's mirrors send the light into the box at {min(angles[at_rest]):.4g} deg at "
            "the least: there is no configuration with the mirrors at rest, so they cannot be "
            "taken out. This file cannot be sampled as it is."
        )
    keep_configuration(probe, at_rest + 1)
    surfaces = read_surfaces(probe)  # a configuration may set distances

    wave = read_settings(probe)["primary_wavelength"]
    before = radial_output(probe, box + 1, wave)
    distance_mm = sum(abs(float(surfaces[i]["thickness"])) for i in range(stop, box))

    # From the box backwards, so that the numbers of the surfaces still to go do not change
    for index in range(box - 1, 0, -1):
        if index != stop:
            probe.oss.LDE.RemoveSurfaceAt(index)
    surface = probe.oss.LDE.GetSurfaceAt(STOP_SURFACE)
    surface.ThicknessCell.MakeSolveFixed()
    surface.Thickness = distance_mm
    probe.oss.update_status()

    new_box = box_surface(read_surfaces(probe))
    after = radial_output(probe, new_box + 1, wave)
    difference = max(abs(a - b) for old, new in zip(before, after) for a, b in zip(old, new))
    if new_box != STOP_SURFACE + 1 or not difference < UNFOLD_TOLERANCE:
        raise RuntimeError(
            f"unfolding changed the rays behind the box by {difference} (before {before}, "
            f"after {after})"
        )
    return {
        "surfaces_removed": box - 2,
        "stop_to_box_mm": distance_mm,
        "largest_difference": difference,
        "scan_angles_deg": distinct_angles([angle for each in angles for angle in each]),
    }


def set_field_angles(probe: Probe, angles_deg: Sequence[float]) -> None:
    """Give the system these field angles along y (degrees), and no other fields.

    A file with more fields than angles has the last angle repeated.
    """
    fields = probe.oss.SystemData.Fields
    if "Angle" not in str(read_settings(probe)["field_type"]):
        fields.SetFieldType(probe.zos.ZOSAPI.SystemData.FieldType.Angle)
    while fields.NumberOfFields < len(angles_deg):
        fields.AddField(0.0, angles_deg[fields.NumberOfFields], 1.0)
    wanted = [*angles_deg, *[angles_deg[-1]] * (fields.NumberOfFields - len(angles_deg))]
    for number, angle in enumerate(wanted, start=1):
        fields.GetField(number).X = 0.0
        fields.GetField(number).Y = angle
    probe.oss.update_status()
    held = [(field["x"], field["y"]) for field in read_settings(probe)["fields"]]
    if any(abs(x) + abs(y - angle) > 1e-9 for (x, y), angle in zip(held, wanted, strict=True)):
        raise RuntimeError(f"the fields did not take the angles {wanted}: {held}")


def field_angles_deg(probe: Probe) -> list[float]:
    """The angle to the axis (degrees) at which each of the file's fields enters: for fields given
    as heights, that of its chief ray at the stop."""
    settings = read_settings(probe)
    points = [(field["x"], field["y"]) for field in settings["fields"]]
    if "Angle" in str(settings["field_type"]):
        return [
            math.degrees(
                math.atan(math.hypot(math.tan(math.radians(x)), math.tan(math.radians(y))))
            )
            if x
            else abs(y)
            for x, y in points
        ]
    largest = max(math.hypot(x, y) for x, y in points)
    if not largest:
        return [0.0] * len(points)
    chief_rays = [(x / largest, y / largest, 0.0, 0.0) for x, y in points]
    traced = probe.trace(chief_rays, STOP_SURFACE, settings["primary_wavelength"])
    if any(result["error"] or not result["n"] for result in traced):
        raise RuntimeError(f"a chief ray was not traced: {traced}")
    return [math.degrees(math.atan2(math.hypot(r["l"], r["m"]), r["n"])) for r in traced]


def normalise_fields_radially(probe: Probe) -> None:
    """Have Zemax scale field coordinates by the largest distance from the axis, as this tool
    does, not by the largest x and y apart."""
    fields = probe.oss.SystemData.Fields
    if "Rect" in str(getattr(fields, "Normalization", "")):
        fields.Normalization = probe.zos.ZOSAPI.SystemData.FieldNormalizationType.Radial
        probe.oss.update_status()


def clear_vignetting_factors(probe: Probe) -> None:
    """Set the fields' vignetting factors to zero: they squeeze the beam that Zemax launches."""
    fields = probe.oss.SystemData.Fields
    for number in range(1, fields.NumberOfFields + 1):
        field = fields.GetField(number)
        for name in VIGNETTING_FACTORS:
            if getattr(field, name, 0.0):
                setattr(field, name, 0.0)


def beam_as_diameter(probe: Probe) -> None:
    """Give the beam by its entrance pupil diameter, if the file gives it in a way (such as an
    f-number) that ``pupil`` does not know."""
    kind = str(read_settings(probe)["aperture_type"])
    if kind in (ENTRANCE_PUPIL_DIAMETER, FLOAT_BY_STOP_SIZE):
        return
    diameter_mm = probe.operand("EPDI")
    if not diameter_mm or not diameter_mm > 0:
        raise RuntimeError(f"Zemax gives no beam diameter for this file ({kind}): {diameter_mm}")
    aperture = probe.oss.SystemData.Aperture
    aperture.ApertureType = probe.zos.ZOSAPI.SystemData.ZemaxApertureType.EntrancePupilDiameter
    aperture.ApertureValue = diameter_mm
    probe.oss.update_status()
    settings = read_settings(probe)
    held = (str(settings["aperture_type"]), settings["aperture_value"])
    if held[0] != ENTRANCE_PUPIL_DIAMETER or abs(held[1] - diameter_mm) > 1e-9:
        raise RuntimeError(f"the beam did not take a diameter of {diameter_mm} mm: {held}")


def prepare(probe: Probe, angles_deg: Sequence[float] | None = None) -> dict[str, Any]:
    """Prepare the loaded file; give it the fields ``angles_deg`` if they are given.

    Returns
    -------
    dict
        ``settings_as_authored``; ``unfolded_before_box`` (``unfold_before_box``);
        ``field_angles_deg``, the angles to the axis of the file's fields or of its scan;
        ``own_pupil_radius_mm``, of the file's own beam; ``surfaces`` and ``settings`` as they are
        now, and ``box_surface``.
    """
    authored = read_settings(probe)
    check_layout(read_surfaces(probe))
    normalise_fields_radially(probe)
    unfolded = unfold_before_box(probe)
    beam_as_diameter(probe)
    clear_vignetting_factors(probe)
    own_angles = distinct_angles(
        unfolded["scan_angles_deg"] if unfolded else field_angles_deg(probe)
    )
    set_field_angles(probe, angles_deg or own_angles)
    surfaces, settings = read_surfaces(probe), read_settings(probe)
    box = box_surface(surfaces)
    if not surfaces[STOP_SURFACE]["is_stop"] or box <= STOP_SURFACE:
        raise RuntimeError("expected a stop on surface 1, in front of the box")
    return {
        "settings_as_authored": authored,
        "unfolded_before_box": unfolded,
        "field_angles_deg": own_angles,
        "own_pupil_radius_mm": entrance_pupil_radius_mm(settings, surfaces),
        "surfaces": surfaces,
        "settings": settings,
        "box_surface": box,
    }
