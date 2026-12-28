"""The wavelengths at which a black box works.

The glass data behind a maker's black box need not reach every wavelength that a user asks for.
The box then gives an error for every ray. What it refuses is found by tracing, one wavelength at a
time: with one refused wavelength among those set, a box has been seen to give an error at all of
them. The range is then shortened to what works, and the user is told.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from whitebox_maker.probe_blackbox import Probe, read_surfaces

STEP_UM = 0.005  # in which the end of the working range is looked for
# On the axis, so that no rim stops them: an error means the wavelength is refused
RAYS = [(0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.5), (0.0, 0.0, 0.5, 0.0)]


def set_wavelengths(probe: Probe, wavelengths_um: Sequence[float]) -> None:
    """Give the system exactly these wavelengths."""
    held = probe.oss.SystemData.Wavelengths
    while held.NumberOfWavelengths < len(wavelengths_um):
        held.AddWavelength(wavelengths_um[0], 1.0)
    while held.NumberOfWavelengths > len(wavelengths_um):
        held.RemoveWavelength(held.NumberOfWavelengths)
    for number, um in enumerate(wavelengths_um, start=1):
        held.GetWavelength(number).Wavelength = um


def refused(probe: Probe, box: int, um: float) -> bool:
    """Whether the black box gives an error (or no direction) for rays on its axis at ``um``."""
    set_wavelengths(probe, [um])
    try:
        traced = probe.trace(RAYS, box + 1, 1)
    except RuntimeError:  # Zemax cannot trace the system at all at this wavelength
        return True
    return any(result.get("error") or not result.get("n") for result in traced)


def glass_behind_box(surfaces: list[dict[str, Any]], box: int) -> list[int]:
    """The surfaces further back than the air behind the box that hold a glass (a coverslip,
    the water of a specimen)."""
    return [
        row["surface"]
        for row in surfaces
        if row["surface"] > box + 1 and str(row.get("material") or "").strip()
    ]


def remove_glass_behind_box(probe: Probe, box: int) -> list[int]:
    """Replace the glass behind the box and its air gap by air; return the surfaces changed.

    No sampled ray goes there: the samples end at the back of the box and the check rays at the
    end of the air gap. But Zemax traces nothing at a wavelength that any glass of the file lacks.

    Raises
    ------
    RuntimeError
        If Zemax keeps a glass.
    """
    changed = glass_behind_box(read_surfaces(probe), box)
    for number in changed:
        surface = probe.oss.LDE.GetSurfaceAt(number)
        surface.MaterialCell.MakeSolveFixed()
        surface.Material = ""
    probe.oss.update_status()
    left = glass_behind_box(read_surfaces(probe), box)
    if left:
        raise RuntimeError(f"Zemax kept the glass behind the black box, on surfaces {left}")
    return changed


def last_working(probe: Probe, box: int, refused_um: float, works_um: float) -> float:
    """The first wavelength that works, in steps from the end ``refused_um`` to ``works_um``."""
    direction = 1 if works_um > refused_um else -1
    steps = int(abs(works_um - refused_um) / STEP_UM + 1e-9)
    for number in range(1, steps + 1):
        um = round(refused_um + direction * number * STEP_UM, 6)
        if not refused(probe, box, um):
            return um
    return works_um


def working_range(
    probe: Probe, box: int, wavelengths_um: Sequence[float], own_um: Sequence[float]
) -> dict[str, Any] | None:
    """Try each of ``wavelengths_um``; None if the black box takes them all.

    Returns
    -------
    dict or None
        ``asked_um`` and ``used_um`` (the shortest and longest asked for, and those that work, in
        steps of ``STEP_UM``) and ``refused_um``.

    Raises
    ------
    RuntimeError
        If the box refuses one of the file's own wavelengths, or one between two that work.
    """
    tried = sorted(set(wavelengths_um) | set(own_um))
    bad = [um for um in tried if refused(probe, box, um)]
    if not bad:
        return None
    listed = ", ".join(f"{1000 * um:g}" for um in bad)
    if set(bad) & set(own_um):
        raise RuntimeError(
            f"Zemax traces no ray through the black box at {listed} nm, though the maker's file "
            "has such a wavelength. Check in OpticStudio that the maker's file traces."
        )
    good = [um for um in tried if um not in bad]
    if any(good[0] < um < good[-1] for um in bad):
        raise RuntimeError(
            f"the black box refuses {listed} nm but works at shorter and longer wavelengths. "
            "Choose a range without them, with --from-nm and --to-nm."
        )
    shorter = [um for um in bad if um < good[0]]
    longer = [um for um in bad if um > good[-1]]
    shortest = last_working(probe, box, tried[0], good[0]) if shorter else good[0]
    longest = last_working(probe, box, tried[-1], good[-1]) if longer else good[-1]
    return {"asked_um": [tried[0], tried[-1]], "used_um": [shortest, longest], "refused_um": bad}


def notice(fall_back: dict[str, Any]) -> str:
    """What the user is told of a range that was shortened."""
    asked, used = fall_back["asked_um"], fall_back["used_um"]
    return (
        f"NOTE: of {1000 * asked[0]:g} to {1000 * asked[1]:g} nm, the black box works only from "
        f"{1000 * used[0]:g} to {1000 * used[1]:g} nm (tried in steps of {1000 * STEP_UM:g} nm), "
        "so only that is sampled. There is nothing to change by hand."
    )
