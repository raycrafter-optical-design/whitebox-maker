"""Put a fit, a housing and the facts about a lens together into one white box file.

    whitebox-maker build <fit>.json --housing <housing>.json --maker Acme ...
    whitebox-maker build <fit>.json --template lens.toml      # a text file to fill in

What does not go together (a housing longer than the lens, a field wider than the fit) is said in
plain words. Where it cannot be settled without the user, nothing is written.
"""

from __future__ import annotations

import argparse
import datetime
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from whitebox_maker import facts as lens_facts
from whitebox_maker import surrogate_file
from whitebox_maker.facts import FactsError
from whitebox_maker.fit_blackbox import (
    acceptance,
    band_folders,
    own_beam_radius_mm,
    own_field_angles_deg,
)
from whitebox_maker.housing import from_json, from_step
from whitebox_maker.housing_outline import Housing
from whitebox_maker.lens_rays import fits_somehow, light_enters_left, reach
from whitebox_maker.pupil import FLOAT_BY_STOP_SIZE
from whitebox_maker.surrogate_file import Surrogate
from whitebox_maker.white_box_file import (
    OBJECTIVE,
    SCAN_LENS,
    MakerFile,
    Transmission,
    WhiteBox,
    WhiteBoxError,
    file_name,
    white_box_from_dict,
    write_white_box,
)
from whitebox_maker.zemax_archive import file_record

SAME_LENGTH_MM = 0.1  # a housing within this of the lens's length sits exactly on it
SHORTEST_SHARE = 0.9  # a housing shorter than this share of the lens is probably another lens's
# The facts that go into the file under their own name
COPIED = (
    "maker",
    "part_number",
    "kind",
    "listed_name",
    "description",
    "notes",
    "input_side",
    "output_side",
    "input_stop_radius_mm",
    "maker_field_deg",
    "scan_mirror_distance_mm",
    "numerical_aperture",
    "cover_glass_mm",
    "water_behind_cover_glass_mm",
    "coated_for_nm",
    "drawn_radius_mm",
)


@dataclass
class Found:
    """What the samples and the maker's file say of a lens, so that the user need not."""

    facts: dict[str, Any] = field(default_factory=dict)
    remarks: dict[str, str] = field(default_factory=dict)  # for each, where it comes from
    maker_files: list[MakerFile] = field(default_factory=list)

    def add(self, name: str, value: Any, remark: str) -> None:
        """Note an answer."""
        self.facts[name], self.remarks[name] = value, remark


def read_fit(path: Path) -> tuple[dict[str, Any], Surrogate]:
    """A fit as its file has it, and ready to trace with.

    Raises
    ------
    ValueError
        If there is no such file, or it is not a fit.
    """
    if not path.is_file():
        raise ValueError(f"there is no file {path}. Give what whitebox-maker fit wrote.")
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        # Every check of the finished file, before anything is asked of the user
        checked = {"format": "raycrafter-whitebox", "version": "1.0", "fit": content}
        white_box_from_dict(checked | {"maker": "-", "part_number": "-", "kind": "other"})
    except (UnicodeDecodeError, json.JSONDecodeError, WhiteBoxError) as error:
        raise ValueError(f"{path} is not a fit made by whitebox-maker fit: {error}") from error
    return content, surrogate_file.from_dict(content, str(path))


def look_in_samples(samples: Path, fit: Surrogate) -> Found:
    """What the folder of samples says: the maker's own field, a real stop, and the maker's
    files with their SHA-256."""
    runs = band_folders(samples) if samples.is_dir() else []
    record = (runs[0] if runs else samples) / "info.json"
    if not record.is_file():
        raise ValueError(f"there are no samples in {samples}.")
    info = json.loads(record.read_text(encoding="utf-8"))
    if info.get("archive") != fit.source.get("archive"):
        raise ValueError(
            f"the samples in {samples} are of {info.get('archive')}, but the fit was made from "
            f"{fit.source.get('archive')}: give the samples of the same lens."
        )
    found = Found(maker_files=_maker_files_of(info))
    fit_deg = fit.source.get("domain_sampled", {}).get("largest_field_deg", 0.0)
    own_deg = max(own_field_angles_deg(info))
    if 0.0 < own_deg < fit_deg - 0.05:
        found.add(
            "maker_field_deg",
            round(own_deg, 3),
            f"Found: the widest in the maker's file. The fit goes to {fit_deg:g} degrees.",
        )
    if str(info.get("settings_as_authored", {}).get("aperture_type")) == FLOAT_BY_STOP_SIZE:
        found.add(
            "input_stop_radius_mm",
            round(own_beam_radius_mm(info), 6),
            "Found: the maker's file has a stop with an edge there.",
        )
    return found


def _maker_files_of(info: Mapping[str, Any]) -> list[MakerFile]:
    """The maker's files as the sampling recorded them (``zemax_archive``): names, no folders."""
    record = info.get("vendor_files") or {}
    files = []
    if record.get("zar"):
        files.append((record["zar"], record.get("zar_sha256", "")))
    loose = record.get("loose_files") or {}
    files += [(each["name"], each["sha256"]) for each in loose.values()]
    boxes = (record.get("black_boxes") or {}).get("in_zemax", [])
    files += [(each["name"], each["sha256"]) for each in boxes]
    return [MakerFile(name, sha256) for name, sha256 in dict.fromkeys(files)]


def record_maker_file(maker_file: Path, fit: Surrogate, found: Found) -> None:
    """Add a maker's file that the user points at, after checking that it is the one sampled.

    Raises
    ------
    ValueError
        If it is another file than the fit, or the samples, say.
    """
    if not maker_file.is_file():
        raise ValueError(f"there is no file {maker_file}. Give the path to the maker's Zemax file.")
    sampled = fit.source.get("archive")
    if sampled and maker_file.name != sampled:
        raise ValueError(
            f"the fit was made from {sampled}, not from {maker_file.name}: give that file."
        )
    record = file_record(maker_file)
    this = MakerFile(record["name"], record["sha256"])
    of_that_name = [each for each in found.maker_files if each.name == this.name and each.sha256]
    if of_that_name and this not in of_that_name:
        raise ValueError(
            f"{maker_file.name} is not the file that was sampled: it has the same name and other "
            "contents. Sample it again, or give the file that was used."
        )
    if this not in found.maker_files:
        found.maker_files.insert(0, this)


def read_housing(path: Path) -> tuple[Housing, bool]:
    """A housing from its JSON outline or a STEP file, and whether end A is known to be where
    light goes in (it is by definition in an outline, and unknown in a STEP file)."""
    if not path.is_file():
        raise ValueError(f"there is no file {path}. Give the housing's outline or STEP file.")
    if path.suffix.lower() == ".json":
        return from_json(path.read_text(encoding="utf-8-sig")), True
    return from_step(path)[0], False


def settle_housing(
    housing: Housing, end_a_known: bool, fit: Surrogate, facts: Mapping[str, Any]
) -> tuple[Housing, float, list[str]]:
    """The housing the right way round, how far its end B is behind the output plane (mm), and
    what the user should know.

    Raises
    ------
    FactsError
        If it takes the user to say which way round it is, or which end fits.
    """
    notes = []
    light = reach(fit)
    by_rays = light_enters_left(housing, light)
    enters = facts.get("housing_light_enters")
    if enters is None and not end_a_known:
        if by_rays is None:
            raise FactsError(
                "which way round is the housing? The STEP file does not say, and light would "
                + (
                    "fit through it either way"
                    if fits_somehow(housing, light)
                    else "not fit through it either way (is it the STEP file of the same lens?)"
                )
                + ". Look at its picture (whitebox-maker housing draws it), and add "
                "--housing-light-enters left or --housing-light-enters right: the end where "
                "light goes into the lens."
            )
        enters = "left" if by_rays else "right"
        notes.append(
            f"The housing's {enters} end is taken to be where light goes in, as the light would "
            "not fit through it the other way round."
        )
    elif by_rays is not None and by_rays != (enters != "right"):
        notes.append(
            f"Is the housing the wrong way round? Light reaches {light.front_mm:.1f} mm from the "
            f"axis where it goes in and {light.back_mm:.1f} mm where it comes out, which fits "
            "better if the housing is turned."
        )
    if enters == "right":
        housing = housing.reversed()

    if "housing_joint_mm" in facts or "housing_colour" in facts:
        changed = housing.as_dict()
        changed["joint_mm"] = facts.get("housing_joint_mm", housing.joint_mm)
        changed["colour"] = facts.get("housing_colour", housing.colour)
        housing = from_json(json.dumps(changed))
    if housing.colour is None:
        notes.append("The housing has no colour: add --housing-colour, or it is drawn grey.")
    return housing, _end_b_behind_mm(housing, fit, facts), notes


def _end_b_behind_mm(housing: Housing, fit: Surrogate, facts: Mapping[str, Any]) -> float:
    """How far end B of the housing is behind the output plane."""
    if "housing_ends_behind_mm" in facts:
        if "housing_fits" in facts:
            raise FactsError(
                "give either --housing-fits or --housing-ends-behind-mm, not both: each says where "
                "the housing sits."
            )
        return float(facts["housing_ends_behind_mm"])
    lens_mm = fit.output_plane_z_mm - fit.lens_front_z_mm
    longer_mm = housing.length_mm - lens_mm
    fits = facts.get("housing_fits")
    if fits is None and abs(longer_mm) > SAME_LENGTH_MM:
        raise FactsError(
            f"the housing is {abs(longer_mm):.2f} mm {'longer' if longer_mm > 0 else 'shorter'} "
            f"than the lens in the maker's Zemax file ({housing.length_mm:.2f} mm, and "
            f"{lens_mm:.2f} mm). Which end fits?\n"
            "  --housing-fits B   the end where light comes out (usual where a thread sticks out "
            "at the other end)\n"
            "  --housing-fits A   the end where light goes in\n"
            "  --housing-ends-behind-mm 1.5   neither: its end B is 1.5 mm behind the lens's"
        )
    return round(longer_mm, 3) if fits == "A" else 0.0


def doubts(box: WhiteBox, fit: Surrogate) -> list[str]:
    """What in a white box does not go together, but can be so."""
    said = []
    if box.focus_side == "none":
        said.append(
            "This fit does not bring parallel light to a focus behind the lens. If the maker has a "
            "Zemax file for the other direction, sample that one."
        )
    if box.maker_field_deg and box.maker_field_deg > box.fit_field_deg + 0.05:
        said.append(
            f"The maker's file goes to {box.maker_field_deg:g} degrees and the fit only to "
            f"{box.fit_field_deg:.3g}: light beyond that is refused. To go further, sample again "
            f"with --field-deg {box.maker_field_deg:g}."
        )
    if box.input_stop_radius_mm and box.input_stop_radius_mm > box.fit_radius_mm:
        said.append(
            f"The stop's radius, {box.input_stop_radius_mm:g} mm, is more than the "
            f"{box.fit_radius_mm:.3g} mm that the fit covers, so it stops nothing. Is it a "
            "diameter?"
        )
    if box.numerical_aperture:
        needed_mm = box.focal_length_mm * box.numerical_aperture
        if needed_mm > 1.05 * box.fit_radius_mm:
            said.append(
                f"An NA of {box.numerical_aperture:g} needs a beam {2 * needed_mm:.3g} mm wide, "
                f"and the fit covers {2 * box.fit_radius_mm:.3g} mm. To reach it, sample again "
                f"with --beam-mm {2.1 * needed_mm:.3g}."
            )
    if box.kind != OBJECTIVE and (box.cover_glass_mm or box.water_behind_cover_glass_mm):
        said.append(f"A cover glass is given, but the lens is a {box.kind}, not an objective.")
    if box.kind != SCAN_LENS and box.scan_mirror_distance_mm:
        said.append(f"A scan mirror distance is given, but the lens is a {box.kind}.")
    first_nm, last_nm = box.wavelengths_nm[0], box.wavelengths_nm[-1]
    if box.transmission:
        table = box.transmission.wavelengths_nm
        if table[0] > last_nm or table[-1] < first_nm:
            said.append(
                "The transmission is given only for wavelengths that the fit does not have."
            )
        if not box.transmission.source:
            said.append("The transmission has no source: add --transmission-source.")
    if box.coated_for_nm and not first_nm <= box.coated_for_nm <= last_nm:
        said.append(
            f"The lens is said to be coated for {box.coated_for_nm:g} nm, which the fit "
            f"({first_nm:g} to {last_nm:g} nm) does not have."
        )
    if (
        box.housing
        and reach(fit, box.maker_field_deg).widest_mm > box.housing.widest_diameter_mm / 2
    ):
        said.append("Light goes wider than the housing. Is this the housing of the same lens?")
    if box.housing and box.housing.length_mm < SHORTEST_SHARE * box.body_length_mm:
        said.append(
            f"The housing is {box.housing.length_mm:.1f} mm long and the lens in the maker's Zemax "
            f"file {box.body_length_mm:.1f} mm, so glass would stick out of it. Is this the housing "
            "of the same lens?"
        )
    return said


def white_box(
    fit_content: dict[str, Any],
    fit: Surrogate,
    given: Mapping[str, Any],
    found: Found,
    housing: tuple[Housing, bool] | None = None,
) -> tuple[WhiteBox, list[str]]:
    """The finished white box, and what the user should know about it.

    Parameters
    ----------
    fit_content, fit
        From ``read_fit``.
    given : dict
        The facts the user gave; they win over those found.
    found : Found
        What the samples and the maker's file say.
    housing : tuple, optional
        From ``read_housing``.

    Raises
    ------
    FactsError
        If something is missing or cannot be right.
    """
    facts = {**found.facts, **given}
    wanted = lens_facts.missing(facts)
    if wanted:
        raise FactsError("still needed about this lens:\n" + lens_facts.ask_for(wanted))
    if facts["part_number"].lower().startswith(facts["maker"].lower() + " "):
        raise FactsError(
            f"the part number {facts['part_number']!r} begins with the maker's name. Give it "
            "without: the two are put together where they are shown."
        )
    full_name = f"{facts['maker']} {facts['part_number']}"
    if full_name in facts.get("same_optics_as", ()):
        raise FactsError(f"--same-optics-as has {full_name}, which is this lens itself.")

    notes = [f"{lens_facts.BY_NAME[name].name}: {facts[name]:g}. {found.remarks[name]}"
             for name in found.facts if name not in given]  # fmt: skip
    placed: dict[str, Any] = {}
    if housing is not None:
        outline, behind_mm, said = settle_housing(*housing, fit, facts)
        placed = {"housing": outline, "housing_ends_behind_mm": behind_mm}
        notes += said
    elif any(name.startswith("housing_") for name in given):
        notes.append("There are facts about a housing, but no housing: add it with --housing.")

    transmission = None
    if "transmission" in facts:
        pairs = sorted(facts["transmission"])
        transmission = Transmission(
            tuple(float(nm) for nm, _share in pairs),
            tuple(float(share) for _nm, share in pairs),
            facts.get("transmission_source", ""),
        )
    passed = all(row["ok"] for row in acceptance(fit))
    box = WhiteBox(
        fit=fit_content,
        **{name: facts[name] for name in COPIED if name in facts},
        **placed,
        transmission=transmission,
        same_optics_as=tuple(facts.get("same_optics_as", ())),
        maker_files=tuple(found.maker_files or [MakerFile(str(fit.source.get("archive", "")), "")]),
        made_with=_this_tool(),
        made_on=datetime.date.today().isoformat(),
        verdict="pass" if passed else "fail",
    )
    return box, notes + doubts(box, fit)


def _this_tool() -> str:
    """The tool's name and version."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return f"whitebox-maker {version('whitebox-maker')}"
    except PackageNotFoundError:  # run from its folder, not installed
        return "whitebox-maker"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The options of the ``build`` command."""
    parser.add_argument("fit_file", type=Path, help="the fit (.json) that 'fit' wrote")
    parser.add_argument(
        "--housing", type=Path, help="the housing: the outline (.json) that 'housing' wrote"
    )
    parser.add_argument(
        "--samples", type=Path, help="the folder of samples, for what the maker's file says"
    )
    parser.add_argument(
        "--maker-file", type=Path, help="the maker's Zemax file, to record exactly which it was"
    )
    parser.add_argument(
        "--template",
        type=Path,
        metavar="FILE",
        help="write a text file of facts to fill in, with what is known already, and stop",
    )
    add_output_arguments(parser)
    lens_facts.add_options(parser)


def add_output_arguments(parser: argparse.ArgumentParser) -> None:
    """The options on the finished file, which ``build`` and ``make`` share."""
    parser.add_argument(
        "--output",
        type=Path,
        help="the file to write, or a folder for it (default: named after the lens, here)",
    )
    parser.add_argument(
        "--even-if-the-fit-failed",
        action="store_true",
        help="write the white box though its fit is not close enough to Zemax; it is marked so",
    )


def run(options: argparse.Namespace) -> int:
    """The ``build`` command; return the exit status."""
    given = lens_facts.from_options(options)
    fit_content, fit = read_fit(options.fit_file)
    found = look_in_samples(options.samples, fit) if options.samples else Found()
    if options.maker_file:
        record_maker_file(options.maker_file, fit, found)
    if options.template:
        return write_template(options.template, {**found.facts, **given}, found.remarks)
    housing = read_housing(options.housing) if options.housing else None
    finish(fit_content, fit, given, found, housing, options.output, options.even_if_the_fit_failed)
    return 0


def write_template(path: Path, known: Mapping[str, Any], remarks: Mapping[str, str]) -> int:
    """Write the text file of facts, never over one that is there; return the exit status."""
    if path.exists():
        raise ValueError(f"{path} is there already. Give another name, or remove it first.")
    path.write_text(lens_facts.template(known, remarks), encoding="utf-8", newline="\n")
    print(f"{path} is ready to fill in. Then run build again with --facts {path}")
    return 0


def finish(
    fit_content: dict[str, Any],
    fit: Surrogate,
    given: Mapping[str, Any],
    found: Found,
    housing: tuple[Housing, bool] | None,
    output: Path | None,
    even_if_failed: bool,
) -> tuple[WhiteBox, Path]:
    """Make the white box, write its file and say what it holds.

    Raises
    ------
    ValueError
        If something is missing or wrong; nothing is then written.
    """
    box, notes = white_box(fit_content, fit, given, found, housing)
    failed = [row for row in acceptance(fit) if not row["ok"]]
    if failed and not even_if_failed:
        raise ValueError(
            "the fit is not close enough to Zemax, so no white box was made from it: "
            + "; ".join(f"{r['name']} {r['value']:.3g}, limit {r['limit']:g}" for r in failed)
            + ". Sample a smaller field or beam. To have the file nevertheless, marked as failed, "
            "add --even-if-the-fit-failed."
        )
    name = file_name(box.maker, box.part_number)
    path = output or Path(name)
    if path.is_dir():
        path = path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    write_white_box(box, path)
    for note in notes:
        print(f"NOTE  {note}")
    ranges = ", ".join(
        f"{low:g} to {high:g}" if high > low else f"{low:g}"
        for low, high in box.wavelength_ranges_nm
    )
    print(
        f"{box.full_name}, {box.kind}: focal length {box.focal_length_mm:.2f} mm; {ranges} nm; "
        f"light to {box.fit_field_deg:.3g} degrees, beam to {2 * box.fit_radius_mm:.3g} mm\n"
        f"White box written to {path}"
    )
    return box, path
