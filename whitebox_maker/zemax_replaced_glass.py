"""A glass of a maker's lens file replaced by another before Zemax traces it.

The plan is a dictionary (see ``known_lenses.REPLACED_GLASS``): ``from`` (what the file has;
anything else stops the run), ``surfaces`` (the file's surfaces that hold it), ``nd``, ``vd`` and
``dpgf`` of Zemax's model glass, ``to`` and ``reason`` in words. It is done by script, never by
hand. Every value is read back from Zemax; a difference stops the run.

ZOSPy is not imported here, so this can be tested anywhere.
"""

from __future__ import annotations

import math
from typing import Any

SETTING = "replaced_glass"
MODEL = "MaterialModel"  # Zemax's name for the solve of a model glass
KEYS = {"from", "surfaces", "nd", "vd", "dpgf", "to", "reason"}
TOLERANCE = 1e-9  # a value read back against the one set


def check_plan(plan: dict[str, Any]) -> None:
    """Check a ``replaced_glass`` entry.

    Raises
    ------
    ValueError
        If a key is missing or unknown, the surfaces are not a list of whole numbers, or a number
        is not finite (the index must be above 1 and the Abbe number above 0).
    """
    missing, unknown = KEYS - set(plan), set(plan) - KEYS
    if missing or unknown:
        raise ValueError(f"{SETTING}: missing {sorted(missing)}, unknown {sorted(unknown)}")
    surfaces = plan["surfaces"]
    if not surfaces or not all(isinstance(n, int) and not isinstance(n, bool) for n in surfaces):
        raise ValueError(f"{SETTING}: surfaces must be a list of surface numbers")
    for key in ("nd", "vd", "dpgf"):
        if isinstance(plan[key], bool) or not isinstance(plan[key], int | float):
            raise ValueError(f"{SETTING}: {key} is {plan[key]!r}, not a number")
        if not math.isfinite(plan[key]):
            raise ValueError(f"{SETTING}: {key} is not finite")
    if plan["nd"] <= 1.0 or plan["vd"] <= 0.0:
        raise ValueError(f"{SETTING}: not a glass (nd {plan['nd']}, vd {plan['vd']})")


def replace_glass(zos: Any, oss: Any, plan: dict[str, Any]) -> list[int]:
    """Give each named surface the model glass of ``plan`` and read every value back.

    ``zos`` and ``oss`` are ZOSPy's connection and its optical system, with the file loaded.

    Returns
    -------
    list of int
        The surfaces changed.

    Raises
    ------
    RuntimeError
        If a surface does not hold the glass the plan says it replaces, or what Zemax reads back
        is not what was set.
    """
    check_plan(plan)
    lde = oss.LDE
    for number in plan["surfaces"]:
        surface = lde.GetSurfaceAt(number)
        if str(surface.Material).upper() != plan["from"].upper():
            raise RuntimeError(
                f"surface {number} has {surface.Material!r}, not {plan['from']}: nothing replaced"
            )
    for number in plan["surfaces"]:
        cell = lde.GetSurfaceAt(number).MaterialCell
        # The ZOS-API's way (ZOSPy's ``solvers.material_model`` too); a .NET error is re-raised
        # naming the surface (e.g. if Zemax will not take a solve on the image surface's glass)
        try:
            solve = cell.CreateSolveType(zos.ZOSAPI.Editors.SolveType.MaterialModel)
            model = solve._S_MaterialModel  # noqa: SLF001 (Zemax's name for the solve's data)
            model.IndexNd, model.AbbeVd, model.dPgF = plan["nd"], plan["vd"], plan["dpgf"]
            cell.SetSolveData(solve)
        except Exception as error:  # noqa: BLE001 (OpticStudio raises .NET exceptions)
            raise RuntimeError(
                f"{SETTING}: Zemax refused the model glass on surface {number}: {error}"
            ) from error
    oss.update_status()

    problems = []
    for number in plan["surfaces"]:
        cell = lde.GetSurfaceAt(number).MaterialCell
        solve = cell.GetSolveData()
        if str(solve.Type) != MODEL:
            problems.append(f"surface {number}: solve {solve.Type}")
            continue
        model = solve._S_MaterialModel  # noqa: SLF001
        for key, found in (("nd", model.IndexNd), ("vd", model.AbbeVd), ("dpgf", model.dPgF)):
            if abs(float(found) - plan[key]) > TOLERANCE * max(1.0, abs(plan[key])):
                problems.append(f"surface {number}: {key} reads back {found}")
    if problems:
        raise RuntimeError(f"{SETTING} did not take: {'; '.join(problems)}")
    return list(plan["surfaces"])
