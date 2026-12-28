"""The outline of a lens housing: a few lengths, each with a radius at either end.

It is only a picture of the part and takes no part in tracing light. It is read from the maker's
STEP file (``housing_step``) or typed by hand from a drawing, as JSON::

    {
      "colour": "silver",
      "sections": [
        {"start_mm": 0, "end_mm": 4.5, "start_radius_mm": 12.5, "end_radius_mm": 12.5,
         "marking": "knurl"},
        {"start_mm": 4.5, "end_mm": 43, "start_radius_mm": 17, "end_radius_mm": 17}
      ]
    }

``start_mm`` 0 is end A, where light goes into the white box; the last ``end_mm`` is end B.
``marking`` is "", "knurl" (a thread or knurl) or "scale"; ``band`` is true for a painted ring.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import math
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from whitebox_maker.housing_step import HousingError, Profile, read_profile

MARKINGS = ("", "knurl", "scale")
COLOURS = ("silver", "graphite", "blue")  # the housing colours RayCrafter draws

# What nobody would see in the picture.
RADIUS_STEP_MM = 0.15
SHORTEST_MM = 0.5
SHORTEST_MARKED_MM = 1.0  # a ring or a knurl narrower than this is not marked

# A thread or a grooved grip: at least this many grooves, this close together.
GROOVES = 5
GROOVE_PITCH_MM = 2.0
GROOVE_DEPTH_MM = 0.08
KNURL_TEETH = 40  # a straight knurl has at least this many teeth round the circle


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
    """The sections from end A to end B, and the colour's name (None if it is not known)."""

    sections: tuple[Section, ...]
    colour: str | None = None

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
        return replace(self, sections=sections)

    def to_json(self) -> str:
        """As the JSON text described at the top of this module, one section to a line."""
        lines = ",\n".join(f"    {json.dumps(asdict(section))}" for section in self.sections)
        return f'{{\n  "colour": {json.dumps(self.colour)},\n  "sections": [\n{lines}\n  ]\n}}\n'


def from_json(text: str) -> Housing:
    """Read and check a housing, typed by hand or written by this tool.

    Parameters
    ----------
    text : str
        JSON as described at the top of this module.

    Returns
    -------
    Housing

    Raises
    ------
    HousingError
        Saying which section is wrong and how.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise HousingError(
            f"This is not valid JSON: line {error.lineno}, column {error.colno}: {error.msg}. "
            "Look there for a missing comma, quote or bracket."
        ) from error
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        raise HousingError('The file needs a list called "sections", inside curly brackets.')
    if not data["sections"]:
        raise HousingError('"sections" is empty: give at least one.')
    colour = data.get("colour")
    if colour is not None and colour not in COLOURS:
        raise HousingError(f'"colour" is {colour!r}: use one of {", ".join(COLOURS)}, or null.')

    numbers = ("start_mm", "end_mm", "start_radius_mm", "end_radius_mm")
    sections: list[Section] = []
    for count, item in enumerate(data["sections"], start=1):
        where = f"Section {count}"
        if not isinstance(item, dict):
            raise HousingError(f"{where} must be inside curly brackets.")
        unknown = set(item) - {*numbers, "marking", "band"}
        if unknown:
            raise HousingError(
                f"{where} has {', '.join(sorted(unknown))}, which is not known. The names are "
                f"{', '.join(numbers)}, marking and band."
            )
        for name in numbers:
            value = item.get(name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise HousingError(f"{where} needs a number for {name}.")
        if item.get("marking", "") not in MARKINGS:
            raise HousingError(f'{where}: marking must be "", "knurl" or "scale".')
        if not isinstance(item.get("band", False), bool):
            raise HousingError(f"{where}: band must be true or false.")
        section = Section(**item)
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
    return Housing(tuple(sections), colour)


def from_step(path: str | Path) -> tuple[Housing, Profile, list[str]]:
    """Read the housing from a maker's STEP file.

    Parameters
    ----------
    path : str or pathlib.Path
        The STEP file.

    Returns
    -------
    housing : Housing
        End A is the end that comes first along the file's axis, which means nothing: ask.
    profile : Profile
        What was measured, for the preview picture.
    notes : list of str
        What the user should know or decide.
    """
    profile = read_profile(path)
    housing = simplify(profile)
    notes = [
        f"The file is written in {profile.unit}; everything here is in mm.",
        f"Length {housing.length_mm:.2f} mm, widest diameter {housing.widest_diameter_mm:.2f} mm.",
    ]
    if not any(section.marking for section in housing.sections):
        notes.append(
            "No thread or knurl is modelled in this file. If the lens has one, set "
            '"marking": "knurl" on that section.'
        )
    if housing.colour is None:
        notes.append(
            f'The file gives no usable colour. Set "colour" to one of {", ".join(COLOURS)}.'
        )
    sticking = profile.z_mm[profile.reach_mm - profile.radius_mm > 0.5]
    if len(sticking):
        notes.append(
            f"Something small sticks out between {sticking[0]:.1f} and {sticking[-1]:.1f} mm "
            "from end A (a screw or a pin?). It is left out."
        )
    return housing, profile, notes


def simplify(profile: Profile) -> Housing:
    """Reduce a measured outline to a handful of sections."""
    step = profile.length_mm / len(profile.z_mm)
    radius = profile.radius_mm.copy()

    threaded = _threads(profile.meridians_mm, step)
    radius[threaded] = _fill_grooves(radius, step)[threaded]
    radius = _drop_slivers(radius, step)
    knurled = _long_enough(threaded | (profile.teeth >= KNURL_TEETH), step)
    body_colour, colour = _body_colour(profile)
    painted = np.array([_is_paint(each, body_colour) for each in profile.palette])
    banded = _long_enough(painted[profile.colours], step)

    # Cut where the radius jumps or the marking changes, then wherever a straight line strays.
    labels = knurled.astype(int) + 2 * banded.astype(int)
    jumps = np.abs(np.diff(radius)) > RADIUS_STEP_MM
    borders = np.flatnonzero(jumps | (np.diff(labels) != 0)) + 1
    pieces = []  # [start, end, start radius, end radius, label]
    for first, after in zip([0, *borders], [*borders, len(radius)]):
        corners = _corners(radius[first:after])
        for a, b in zip(corners, corners[1:] or corners):
            # A station stands for half a step either side; carry the line out to there.
            left = first + a if a == 0 else first + a + 0.5
            right = first + b + 1 if first + b == after - 1 else first + b + 0.5
            slope = (radius[first + b] - radius[first + a]) / max(b - a, 1)
            pieces.append(
                [
                    left * step,
                    right * step,
                    radius[first + a] + slope * (left - first - a - 0.5),
                    radius[first + b] + slope * (right - first - b - 0.5),
                    labels[first],
                ]
            )
    _absorb_short(pieces)
    _join_alike(pieces)
    for piece in pieces:
        if _is_flat(piece):
            piece[2] = piece[3] = (piece[2] + piece[3]) / 2

    sections = tuple(
        Section(
            round(float(start), 2),
            round(float(end), 2),
            round(float(start_radius), 2),
            round(float(end_radius), 2),
            "knurl" if label & 1 else "",
            bool(label & 2),
        )
        for start, end, start_radius, end_radius, label in pieces
    )
    return Housing(sections, colour)


def _fill_grooves(radius: np.ndarray, step: float) -> np.ndarray:
    """The radius with every groove narrower than ``GROOVE_PITCH_MM`` filled in."""
    half = max(1, int(round(GROOVE_PITCH_MM / step / 2)))
    return _over_window(_over_window(radius, half, np.max), half, np.min)


def _drop_slivers(radius: np.ndarray, step: float) -> np.ndarray:
    """The radius without the grooves and ridges too narrow to see; slopes are left as they are."""
    half = max(1, int(round(SHORTEST_MM / step / 2)))
    filled = _over_window(_over_window(radius, half, np.max), half, np.min)
    return _over_window(_over_window(filled, half, np.min), half, np.max)


def _over_window(values: np.ndarray, half: int, pick) -> np.ndarray:
    """``pick`` (the largest or smallest) of each value and ``half`` neighbours either side.

    Beyond the ends a slope is carried on, so that a chamfer at an end keeps its size.
    """
    padded = np.pad(values, half, mode="reflect", reflect_type="odd")
    return pick(sliding_window_view(padded, 2 * half + 1), axis=1)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """(first, after last) of each unbroken run of true values."""
    edges = np.flatnonzero(np.diff(np.concatenate([[False], mask, [False]]).astype(int)))
    return list(zip(edges[::2], edges[1::2]))


def _threads(meridians: np.ndarray, step: float) -> np.ndarray:
    """Where the outline, followed along single directions, is a row of evenly spaced grooves."""
    votes = np.zeros(len(meridians), dtype=int)
    for radius in meridians.T:
        grooves = _runs(_fill_grooves(radius, step) - radius > GROOVE_DEPTH_MM)
        row: list[tuple[int, int]] = []
        for groove in [*grooves, None]:
            if groove and (not row or (sum(groove) - sum(row[-1])) / 2 * step <= GROOVE_PITCH_MM):
                row.append(groove)
                continue
            if len(row) >= GROOVES:
                pitches = np.diff([sum(each) / 2 for each in row])
                if pitches.std() < 0.35 * pitches.mean():
                    votes[row[0][0] : row[-1][1]] += 1
            row = [groove] if groove else []
    return votes > meridians.shape[1] / 2


def _long_enough(mask: np.ndarray, step: float) -> np.ndarray:
    """``mask`` with gaps under ``SHORTEST_MM`` closed and short runs dropped."""
    closed = mask.copy()
    for first, after in _runs(~mask):
        if first > 0 and after < len(mask) and (after - first) * step < SHORTEST_MM:
            closed[first:after] = True
    for first, after in _runs(closed):
        if (after - first) * step < SHORTEST_MARKED_MM:
            closed[first:after] = False
    return closed


def _body_colour(profile: Profile) -> tuple[tuple | None, str | None]:
    """The colour of most of the outside, and the name RayCrafter has for it."""
    body = profile.palette[np.bincount(profile.colours).argmax()]
    if body is None:
        return None, None
    hue, saturation, value = colorsys.rgb_to_hsv(*body)
    if saturation < 0.25:
        return body, "silver" if value > 0.6 else "graphite"
    return body, "blue" if 0.5 < hue < 0.72 else None


def _is_paint(colour: tuple | None, body: tuple | None) -> bool:
    """Whether a colour is a strong one that stands out from the body's: a painted ring."""
    if colour is None or colour == body:
        return False
    return colorsys.rgb_to_hsv(*colour)[1] > 0.5


def _corners(radius: np.ndarray) -> list[int]:
    """The fewest points whose joining lines stay within ``RADIUS_STEP_MM`` of the radius."""
    keep = {0, len(radius) - 1}
    waiting = [(0, len(radius) - 1)]
    while waiting:
        first, last = waiting.pop()
        if last - first < 2:
            continue
        line = np.linspace(radius[first], radius[last], last - first + 1)
        off = np.abs(radius[first : last + 1] - line)
        worst = int(off.argmax())
        if off[worst] > RADIUS_STEP_MM:
            keep.add(first + worst)
            waiting += [(first, first + worst), (first + worst, last)]
    return sorted(keep)


def _is_flat(piece: list) -> bool:
    return abs(piece[3] - piece[2]) < 0.05


def _absorb_short(pieces: list[list]) -> None:
    """Share out each piece too short to see between its neighbours.

    A short slope between two radii (a small chamfer) becomes a step where it keeps the area
    under the outline the same; anything else goes to the neighbour nearest to it in radius.
    """
    while len(pieces) > 1:
        number = min(range(len(pieces)), key=lambda n: pieces[n][1] - pieces[n][0])
        start, end, start_radius, end_radius, _ = pieces[number]
        if end - start >= SHORTEST_MM - 1e-6:
            return
        middle = (start_radius + end_radius) / 2
        if 0 < number < len(pieces) - 1:
            before, after = pieces[number - 1], pieces[number + 1]
            low, high = sorted((before[3], after[2]))
            if high - low > 0.05 and low <= middle <= high:
                share = (after[2] - middle) / (after[2] - before[3])
                before[1] = after[0] = start + share * (end - start)
                del pieces[number]
                continue
        neighbours = []
        if number > 0:
            neighbours.append((abs(pieces[number - 1][3] - middle), number - 1))
        if number < len(pieces) - 1:
            neighbours.append((abs(pieces[number + 1][2] - middle), number + 1))
        chosen = min(neighbours)[1]
        other = pieces[chosen]
        flat = _is_flat(other)
        if chosen < number:
            other[1] = end
            if not flat:
                other[3] = end_radius
        else:
            other[0] = start
            if not flat:
                other[2] = start_radius
        del pieces[number]


def _join_alike(pieces: list[list]) -> None:
    """Join neighbours that together are still one straight line."""
    number = 0
    while number < len(pieces) - 1:
        first, second = pieces[number], pieces[number + 1]
        length = second[1] - first[0]
        share = (first[1] - first[0]) / length
        between = first[2] + share * (second[3] - first[2])
        both_flat = _is_flat(first) and _is_flat(second)
        near = max(abs(first[3] - between), abs(second[2] - between)) <= RADIUS_STEP_MM
        if first[4] == second[4] and near and (not both_flat or abs(first[3] - second[2]) < 0.15):
            if both_flat:  # one radius: that of the longer
                radius = first[2] if share >= 0.5 else second[2]
                pieces[number : number + 2] = [[first[0], second[1], radius, radius, first[4]]]
            else:
                pieces[number : number + 2] = [[first[0], second[1], first[2], second[3], first[4]]]
            number = max(number - 1, 0)
        else:
            number += 1


def main(arguments: list[str] | None = None) -> int:
    """Read a STEP file, or check a JSON one, and write the outline and a picture of it.

    Parameters
    ----------
    arguments : list of str, optional
        The command line's arguments; ``sys.argv`` if not given.

    Returns
    -------
    int
        0 if it worked, 1 if the file was refused.
    """
    parser = argparse.ArgumentParser(
        prog="whitebox-maker housing",
        description="Make the outline of a lens housing from its maker's STEP file, or check "
        "one you typed as JSON.",
    )
    parser.add_argument("file", type=Path, help="a STEP file (.step, .stp) or a .json outline")
    parser.add_argument("--output", type=Path, help="where to write the outline (JSON)")
    parser.add_argument("--preview", type=Path, help="where to draw the picture (.png or .svg)")
    parser.add_argument(
        "--reversed", action="store_true", help="turn the outline end for end (swap A and B)"
    )
    options = parser.parse_args(arguments)
    stem = options.file.stem.removesuffix(".housing")
    is_json = options.file.suffix.lower() == ".json"
    default = f"{stem}.reversed.housing.json" if is_json else f"{stem}.housing.json"
    output = options.output or Path(default)  # never over a file that was typed by hand
    preview = options.preview or Path(f"{stem}.housing.png")

    try:
        if is_json:
            if not options.file.is_file():
                raise HousingError(f"There is no file {options.file}.")
            housing = from_json(options.file.read_text(encoding="utf-8-sig"))
            profile, notes = None, ["The outline is good."]
        else:
            housing, profile, notes = from_step(options.file)
    except (HousingError, UnicodeDecodeError) as error:
        print(error, file=sys.stderr)
        return 1
    if options.reversed:
        housing = housing.reversed()

    print("\n".join(notes))
    if not is_json or options.reversed or options.output:
        output.write_text(housing.to_json(), encoding="utf-8")
        print(f"Outline written to {output}")
    try:
        from whitebox_maker.housing_preview import draw

        draw(housing, preview, profile, flipped=options.reversed)
    except ImportError:
        print('No picture: install the drawing part with pip install "whitebox-maker[step]".')
    else:
        print(f"Picture written to {preview}. Please look at it.")
    if not is_json:
        print(
            "The file does not say which end is which. End A must be where light goes into the "
            "white box, and end B where it comes out (for a scan lens, the end towards the "
            "focus). If they are the other way round, run again with --reversed."
        )
    return 0
