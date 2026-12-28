"""The outline of a lens housing as data: a few lengths, each with a radius at either end.

It is only a picture of the part and takes no part in tracing light. This module needs numpy only,
and nothing else of this package.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

MARKINGS = ("", "knurl", "scale")
COLOURS = ("silver", "graphite", "blue")  # the housing colours RayCrafter draws
SECTION_NUMBERS = ("start_mm", "end_mm", "start_radius_mm", "end_radius_mm")


class HousingError(Exception):
    """A housing that cannot be used, said in words the user can act on."""


@dataclass(frozen=True)
class Section:
    """A length of the housing.

    Attributes
    ----------
    start_mm, end_mm : float
        Where it begins and ends, from end A.
    start_radius_mm, end_radius_mm : float
        Its radius at each of those.
    marking : str
        What is on it: "", "knurl" or "scale".
    band : bool
        Whether it is a painted ring.
    """

    start_mm: float
    end_mm: float
    start_radius_mm: float
    end_radius_mm: float
    marking: str = ""
    band: bool = False


@dataclass(frozen=True)
class Housing:
    """The sections from end A to end B, the colour's name (None if it is not known), and, for a
    housing in two halves that move apart, how far from end A they meet (None for any other)."""

    sections: tuple[Section, ...]
    colour: str | None = None
    joint_mm: float | None = None

    @property
    def length_mm(self) -> float:
        """From end A to end B."""
        return self.sections[-1].end_mm

    @property
    def widest_diameter_mm(self) -> float:
        """Twice the largest radius."""
        return 2 * max(max(s.start_radius_mm, s.end_radius_mm) for s in self.sections)

    def radius_at(self, z_mm: np.ndarray) -> np.ndarray:
        """The radius at each position; 0 beyond the ends."""
        z_mm = np.asarray(z_mm, dtype=float)
        radius = np.zeros_like(z_mm)
        for section in self.sections:
            inside = (z_mm >= section.start_mm) & (z_mm <= section.end_mm)
            share = (z_mm[inside] - section.start_mm) / (section.end_mm - section.start_mm)
            change = section.end_radius_mm - section.start_radius_mm
            radius[inside] = section.start_radius_mm + share * change
        return radius

    def reversed(self) -> Housing:
        """The same housing turned end for end."""
        length = self.length_mm
        sections = tuple(
            replace(
                section,
                start_mm=round(length - section.end_mm, 3),
                end_mm=round(length - section.start_mm, 3),
                start_radius_mm=section.end_radius_mm,
                end_radius_mm=section.start_radius_mm,
            )
            for section in self.sections[::-1]
        )
        joint_mm = None if self.joint_mm is None else round(length - self.joint_mm, 3)
        return replace(self, sections=sections, joint_mm=joint_mm)

    def as_dict(self) -> dict[str, Any]:
        """As the objects JSON is written from; ``joint_mm`` only where there is one."""
        joint = {} if self.joint_mm is None else {"joint_mm": self.joint_mm}
        return {"colour": self.colour, **joint, "sections": [asdict(s) for s in self.sections]}

    def to_json(self) -> str:
        """As JSON text, one section to a line."""
        content = self.as_dict()
        sections = ",\n".join(f"    {json.dumps(section)}" for section in content.pop("sections"))
        head = "".join(f"  {json.dumps(k)}: {json.dumps(v)},\n" for k, v in content.items())
        return f'{{\n{head}  "sections": [\n{sections}\n  ]\n}}\n'


def is_number(value: Any) -> bool:
    """Whether a value read from JSON is a finite number (true and false are not)."""
    return type(value) in (int, float) and math.isfinite(value)


def housing_from_dict(data: Any, refuse_unknown: bool = True) -> Housing:
    """Check a housing read from JSON.

    Parameters
    ----------
    data : dict
        ``sections``, and perhaps ``colour`` and ``joint_mm``.
    refuse_unknown : bool
        Whether a name in a section that is not known is a mistake (in a file typed by hand), or
        is passed over (in one that a newer version may have written).

    Raises
    ------
    HousingError
        Saying which section is wrong and how.
    """
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        raise HousingError('The housing needs a list called "sections", inside curly brackets.')
    if not data["sections"]:
        raise HousingError('"sections" is empty: give at least one.')
    colour = data.get("colour")
    if colour is not None and colour not in COLOURS:
        raise HousingError(f'"colour" is {colour!r}: use one of {", ".join(COLOURS)}, or null.')

    sections: list[Section] = []
    for count, item in enumerate(data["sections"], start=1):
        where = f"Section {count}"
        if not isinstance(item, dict):
            raise HousingError(f"{where} must be inside curly brackets.")
        known = {*SECTION_NUMBERS, "marking", "band"}
        unknown = set(item) - known
        if unknown and refuse_unknown:
            raise HousingError(
                f"{where} has {', '.join(sorted(unknown))}, which is not known. The names are "
                f"{', '.join(SECTION_NUMBERS)}, marking and band."
            )
        for name in SECTION_NUMBERS:
            if not is_number(item.get(name)):
                raise HousingError(f"{where} needs a number for {name}.")
        if item.get("marking", "") not in MARKINGS:
            raise HousingError(f'{where}: marking must be "", "knurl" or "scale".')
        if not isinstance(item.get("band", False), bool):
            raise HousingError(f"{where}: band must be true or false.")
        section = Section(**{name: value for name, value in item.items() if name in known})
        if section.end_mm <= section.start_mm:
            raise HousingError(f"{where} ends at {section.end_mm} mm, not after where it starts.")
        if min(section.start_radius_mm, section.end_radius_mm) <= 0:
            raise HousingError(f"{where}: both radii must be more than 0.")
        before = sections[-1].end_mm if sections else 0.0
        if abs(section.start_mm - before) > 0.001:
            what = "the one before it ends" if sections else "end A is"
            raise HousingError(
                f"{where} starts at {section.start_mm} mm but {what} at {before} mm: "
                "make the two the same."
            )
        sections.append(section)

    joint_mm = data.get("joint_mm")
    if joint_mm is not None:
        if not is_number(joint_mm) or not 0 < joint_mm < sections[-1].end_mm:
            raise HousingError(
                f'"joint_mm" is {joint_mm!r}: give how far from end A the two halves of the '
                f"housing meet, between 0 and its length, {sections[-1].end_mm} mm."
            )
    return Housing(tuple(sections), colour, joint_mm)
