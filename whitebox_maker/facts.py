"""What only the user can say about a lens, as options of the command line or as a small text file.

``FACTS`` lists every fact once: the options (``--maker``), the text file (``maker = "Acme"``, a
TOML file) and its comments are all made from it.
"""

from __future__ import annotations

import argparse
import difflib
import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from whitebox_maker.housing_outline import COLOURS, is_number
from whitebox_maker.white_box_file import KINDS

NEEDED = ("maker", "part_number", "kind")
ZERO_MEANS_SOMETHING = ("cover_glass_mm", "water_behind_cover_glass_mm")


class FactsError(ValueError):
    """Something a user said that is missing or cannot be right, in words they can act on."""


@dataclass(frozen=True)
class Fact:
    """One thing to say about a lens.

    Attributes
    ----------
    name : str
        Its name in the text file; the option is the same with hyphens.
    about : str
        What it is, in a sentence or two.
    example : str, number or list
        An example of an answer. Its type is the type wanted.
    choices : tuple of str
        The only answers allowed, if they are few.
    may_be_negative : bool
        For a number: whether it may be below 0.
    group : str
        The heading it begins, in the text file.
    """

    name: str
    about: str
    example: Any
    choices: tuple[str, ...] = ()
    may_be_negative: bool = False
    group: str = ""

    @property
    def option(self) -> str:
        """Its name on the command line."""
        return "--" + self.name.replace("_", "-")


FACTS = (
    Fact("maker", "Who makes the lens.", "Acme", group="These three are needed"),
    Fact("part_number", "Its part number or product name, without the maker.", "SL-50"),
    Fact("kind", f"What it is: {', '.join(KINDS)}.", KINDS[1], choices=KINDS),
    Fact(
        "housing_light_enters",
        "Which end of the housing's picture light goes in at (for a scan lens, the end that faces "
        "the scan mirror; for an objective, the end with the thread).",
        "left",
        choices=("left", "right"),
        group="The housing: only needed where the tool asks",
    ),
    Fact(
        "housing_fits",
        "Where the housing is longer or shorter than the lens in the maker's Zemax file: the end "
        "that is in the same place in both. A is where light goes in, B where it comes out. (Often "
        "a thread sticks out at A, so that B fits.)",
        "B",
        choices=("A", "B"),
    ),
    Fact(
        "housing_ends_behind_mm",
        "Instead, if neither end fits: how far (mm) end B of the housing is behind the end of the "
        "lens in the maker's Zemax file. Less than 0 if it is in front of it.",
        1.5,
        may_be_negative=True,
    ),
    Fact(
        "housing_colour",
        f"The colour it is drawn in: {', '.join(COLOURS)}. Instead of what the STEP file says.",
        "silver",
        choices=COLOURS,
    ),
    Fact(
        "housing_joint_mm",
        "For a housing in two halves that move apart (a correction collar): how far (mm) from "
        "end A they meet.",
        49.4,
    ),
    Fact(
        "listed_name",
        "What to call the lens in a list, if not by its maker and part number.",
        "SL-50 (maker's black box)",
        group="All of the rest may be left out",
    ),
    Fact("description", "One sentence on the lens. Without it one is made from the fit.", "..."),
    Fact("notes", "What a user should know that the numbers do not show.", "..."),
    Fact(
        "input_side",
        "What the side is called where light goes in. By itself: scan mirror, back aperture or "
        "objective, by the kind of lens.",
        "scan mirror",
    ),
    Fact(
        "output_side",
        "What the side is called where light comes out. By itself: focus, sample or image.",
        "focus",
    ),
    Fact(
        "input_stop_radius_mm",
        "The radius (mm) of the stop on the plane where light goes in, if the maker's file has a "
        "real one there. Light further out is stopped.",
        10.0,
    ),
    Fact(
        "maker_field_deg",
        "The largest angle to the axis (degrees) in the maker's own file. Beyond it the white box "
        "still works, but the maker does not say how good the lens is there.",
        11.5,
    ),
    Fact(
        "scan_mirror_distance_mm",
        "How far (mm) in front of the lens the scan mirror belongs, if not where the maker's file "
        "has its stop.",
        37.8,
    ),
    Fact("numerical_aperture", "The NA that the maker states.", 0.5),
    Fact(
        "cover_glass_mm", "The thickness (mm) of cover glass the objective is corrected for.", 0.17
    ),
    Fact(
        "water_behind_cover_glass_mm",
        "The depth (mm) of water behind the cover glass it is corrected for.",
        0.35,
    ),
    Fact(
        "transmission",
        "The share of light (0 to 1) that the whole lens passes, at each wavelength (nm).",
        [[800, 0.86], [1300, 0.86]],
    ),
    Fact("transmission_source", "Who measured that, and how.", "measured at 910 nm"),
    Fact(
        "same_optics_as",
        "Other lenses with the same glass inside and another coating: maker and part number.",
        ["Acme SL-50-B"],
    ),
    Fact("coated_for_nm", "The wavelength (nm) that this one is coated for.", 850),
    Fact(
        "drawn_radius_mm",
        "The radius (mm) the lens is drawn at. By itself: as wide as the light that gets through.",
        16.0,
    ),
)
BY_NAME = {fact.name: fact for fact in FACTS}


def add_options(parser: argparse.ArgumentParser) -> None:
    """Give a command an option for each fact, and ``--facts`` for the text file."""
    group = parser.add_argument_group(
        "facts about the lens", "Each can be an option, or a line in a text file given as --facts."
    )
    group.add_argument(
        "--facts", type=Path, help="a text file of facts (build --template writes one)"
    )
    for fact in FACTS:
        settings: dict[str, Any] = {"help": fact.about.replace("%", "%%"), "default": None}
        if fact.choices:
            settings["choices"] = fact.choices
        elif fact.name == "transmission":
            settings |= {"nargs": "+", "metavar": "NM:SHARE", "type": _pair}
        elif isinstance(fact.example, list):
            settings |= {"nargs": "+", "metavar": "LENS"}
        elif isinstance(fact.example, str):
            settings["metavar"] = "TEXT"
        else:
            settings |= {"type": float, "metavar": "NUMBER"}
        group.add_argument(fact.option, **settings)


def _pair(text: str) -> list[float]:
    """A wavelength and a share of light, as in ``800:0.86``."""
    try:
        nm, share = text.split(":")
        return [float(nm), float(share)]
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: write it like 800:0.86") from error


def from_options(options: argparse.Namespace) -> dict[str, Any]:
    """The facts given: those of the text file, and over them those given as options."""
    facts = read(options.facts) if options.facts else {}
    given = {fact.name: getattr(options, fact.name) for fact in FACTS}
    return facts | checked({name: value for name, value in given.items() if value is not None})


def read(path: Path) -> dict[str, Any]:
    """The facts in a text file; a line with an empty text counts as not answered.

    Raises
    ------
    FactsError
        If the file is missing, or a line of it cannot be read.
    """
    try:
        content = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        raise FactsError(f"there is no file {path}.") from error
    except UnicodeDecodeError as error:
        raise FactsError(f"{path} is not plain text. Save it as UTF-8 text.") from error
    except tomllib.TOMLDecodeError as error:
        raise FactsError(
            f"{path} cannot be read: {error}. Text goes in double quotes, numbers without quotes "
            "or units, and a line that does not count begins with #."
        ) from error
    return checked(content, f" (in {path.name})")


def checked(facts: Mapping[str, Any], where: str = "") -> dict[str, Any]:
    """The facts that were answered, after checking that each is of the right type."""
    answered = {}
    for name, value in facts.items():
        fact = BY_NAME.get(name)
        if fact is None:
            near = difflib.get_close_matches(name, BY_NAME, n=1)
            hint = f" Did you mean {near[0]}?" if near else ""
            raise FactsError(f"{name}{where} is not a fact this tool knows.{hint}")
        if isinstance(value, str):
            value = value.strip()
        if value == "" or value == []:
            continue
        problem = _problem(fact, value)
        if problem:
            raise FactsError(
                f"{name}{where} is {written(value)}: {problem}, "
                f"for example {written(fact.example)}."
            )
        answered[name] = value
    return answered


def _problem(fact: Fact, value: Any) -> str:
    """What is wrong with an answer; "" if nothing is."""
    if fact.choices:
        return "" if value in fact.choices else f"it must be one of {', '.join(fact.choices)}"
    if fact.name == "transmission":
        pairs = isinstance(value, list) and all(
            isinstance(each, list) and len(each) == 2 and all(map(is_number, each))
            for each in value
        )
        if not pairs:
            return "it must be pairs of a wavelength in nm and a share of light"
        if not all(0 <= share <= 1 for _nm, share in value):
            return "a share of light is from 0 to 1 (86 % is 0.86)"
        return ""
    if isinstance(fact.example, list):
        good = isinstance(value, list) and all(isinstance(each, str) and each for each in value)
        return "" if good else "it must be a list of names"
    if isinstance(fact.example, str):
        return "" if isinstance(value, str) else "it must be text in quotes"
    if not is_number(value):
        return "it must be a number"
    if value < 0 and not fact.may_be_negative:
        return "it cannot be less than 0"
    if value == 0 and not fact.may_be_negative and fact.name not in ZERO_MEANS_SOMETHING:
        return "it must be more than 0"
    return ""


def written(value: Any) -> str:
    """A value as it is written in the text file."""
    return json.dumps(value, ensure_ascii=False, default=str)


def template(known: Mapping[str, Any], remarks: Mapping[str, str]) -> str:
    """The text file with every fact, its comments, and the answers that are known already.

    Parameters
    ----------
    known : dict
        Answers that were found or given.
    remarks : dict
        For some facts, a remark such as where the answer was found.
    """
    lines = [
        "# What only you can say about this lens. Text goes in double quotes; numbers have no",
        "# units. A line that begins with # does not count: take the # away to answer it.",
    ]
    for fact in FACTS:
        if fact.group:
            lines += ["", f"# ---- {fact.group} ----"]
        lines += ["", *_as_comment(fact.about)]
        if fact.name in remarks:
            lines += _as_comment(remarks[fact.name])
        if fact.name in known:
            lines.append(f"{fact.name} = {written(known[fact.name])}")
        elif fact.name in NEEDED:
            lines.append(f'{fact.name} = ""')
        else:
            lines.append(f"# {fact.name} = {written(fact.example)}")
    return "\n".join(lines) + "\n"


def _as_comment(text: str) -> list[str]:
    """A comment of the text file, in lines that fit a window."""
    lines, line = [], "#"
    for word in text.split():
        if len(line) + 1 + len(word) > 96:
            lines.append(line)
            line = "#"
        line += " " + word
    return [*lines, line]


def missing(facts: Mapping[str, Any]) -> list[Fact]:
    """The facts that are needed and were not given."""
    return [BY_NAME[name] for name in NEEDED if name not in facts]


def ask_for(wanted: list[Fact]) -> str:
    """The lines that ask for facts that are missing."""
    return "\n".join(
        f"  {fact.option} {written(fact.example)}\n      {fact.about}" for fact in wanted
    )
