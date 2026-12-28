"""Read and write a finished white box: one ``.raycrafter-whitebox`` file per lens.

``read_white_box(path)`` checks everything in the file and gives a ``WhiteBox``. What each field
is, and what is done where one is missing, is in ``docs/FILE.md``.

To use the reader in another program, copy this file and ``housing_outline.py``: they need numpy
only. The rays are traced with the fit (``WhiteBox.fit``), whose format is in ``FORMAT.md``.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from whitebox_maker.housing_outline import (
    Housing,
    HousingError,
    housing_from_dict,
    is_number,
)

FORMAT_NAME = "raycrafter-whitebox"
MAJOR, MINOR = 1, 0
SUFFIX = ".raycrafter-whitebox"
FIT_FORMAT = "blackbox-ray-transfer"
FIT_VERSIONS = (1, 2)  # 2: with separate wavelength bands
HIGHEST_ORDER = 30  # of a fit's polynomials: more is a damaged file, and would fill the memory
FEWEST_TO_INTERPOLATE = 12  # wavelengths a fit (or a band of it) needs for those in between

OBJECTIVE, SCAN_LENS, TUBE_LENS, OTHER = KINDS = (
    "microscope objective",
    "scan lens",
    "tube lens",
    "other",
)
# What the sides are called where the file does not say: where light goes in, and comes out
SIDES_BY_KIND = {
    OBJECTIVE: ("back aperture", "sample"),
    SCAN_LENS: ("scan mirror", "focus"),
    TUBE_LENS: ("objective", "image"),
    OTHER: ("input", "output"),
}
FARTHEST_FOCUS_MM = 10_000.0  # light that meets beyond this is as good as parallel
FOCUS_SIDES = ("output", "input", "none")
VERDICTS = ("pass", "fail")

# Simple fields, and whether a number may also be 0. A missing one is None (a text: "")
TEXTS = ("listed_name", "description", "notes")
POSITIVE = (
    "input_stop_radius_mm",
    "maker_field_deg",
    "scan_mirror_distance_mm",
    "numerical_aperture",
    "coated_for_nm",
    "drawn_radius_mm",
)
ZERO_OR_MORE = ("cover_glass_mm", "water_behind_cover_glass_mm")


class WhiteBoxError(ValueError):
    """A white box file that cannot be used, said in words the user can act on."""


@dataclass(frozen=True)
class Transmission:
    """The share of the light (0 to 1) the whole lens passes, at some wavelengths (nm), and who
    measured it. Between them it is interpolated in a straight line; outside it is unknown."""

    wavelengths_nm: tuple[float, ...]
    values: tuple[float, ...]
    source: str = ""


@dataclass(frozen=True)
class MakerFile:
    """A file of the maker's that the fit was made from: its name, and its SHA-256."""

    name: str
    sha256: str


@dataclass(frozen=True)
class WhiteBox:
    """A finished white box, as its file has it; lengths in mm, angles in degrees.

    A field that the file does not have is None (or empty), except ``input_side``,
    ``output_side`` and ``focus_side``, which are then worked out. The fields are described in
    ``docs/FILE.md``.
    """

    maker: str
    part_number: str
    kind: str
    fit: dict[str, Any] = field(repr=False)
    listed_name: str = ""
    description: str = ""
    notes: str = ""
    input_side: str = ""
    output_side: str = ""
    focus_side: str = ""
    input_stop_radius_mm: float | None = None
    maker_field_deg: float | None = None
    scan_mirror_distance_mm: float | None = None
    numerical_aperture: float | None = None
    cover_glass_mm: float | None = None
    water_behind_cover_glass_mm: float | None = None
    transmission: Transmission | None = None
    same_optics_as: tuple[str, ...] = ()
    coated_for_nm: float | None = None
    drawn_radius_mm: float | None = None
    housing: Housing | None = None
    housing_ends_behind_mm: float = 0.0
    maker_files: tuple[MakerFile, ...] = ()
    made_with: str = ""
    made_on: str = ""
    verdict: str = ""

    def __post_init__(self) -> None:
        sides = SIDES_BY_KIND[self.kind]
        worked_out = {
            "input_side": sides[0],
            "output_side": sides[1],
            "focus_side": focus_side_of(self.fit),
        }
        for name, value in worked_out.items():
            if not getattr(self, name):
                object.__setattr__(self, name, value)

    # ---- what is worked out, and so is not in the file twice

    @property
    def full_name(self) -> str:
        """The maker and the part number, e.g. "Acme SL-50": what other files call the lens."""
        return f"{self.maker} {self.part_number}"

    @property
    def name_in_lists(self) -> str:
        """``listed_name``, or the full name where there is none."""
        return self.listed_name or self.full_name

    @property
    def middle(self) -> dict[str, Any]:
        """The fit at its middle wavelength, where the focal length is quoted."""
        return self.fit["wavelengths"][len(self.fit["wavelengths"]) // 2]

    @property
    def focal_length_mm(self) -> float:
        """The focal length at the middle wavelength."""
        return self.middle["paraxial"]["effective_focal_length_mm"]

    @property
    def body_front_mm(self) -> float:
        """The front of the lens's body, behind the plane on which rays are given."""
        return self.fit["geometry"]["lens_front_z_mm"]

    @property
    def body_length_mm(self) -> float:
        """From the front of the body to the plane that rays leave on (the output plane)."""
        return self.fit["geometry"]["output_plane_z_mm"] - self.body_front_mm

    @property
    def fit_radius_mm(self) -> float:
        """How far from the axis light may be on the input plane."""
        return self.fit["domain"]["radius_mm"]

    @property
    def fit_field_deg(self) -> float:
        """The largest angle to the axis at which light may enter."""
        return math.degrees(math.asin(self.fit["domain"]["sine"]))

    @property
    def wavelengths_nm(self) -> list[float]:
        """The wavelengths of the fit."""
        return [1000.0 * entry["um"] for entry in self.fit["wavelengths"]]

    @property
    def wavelength_ranges_nm(self) -> list[tuple[float, float]]:
        """The ranges in which any wavelength will do. With too few wavelengths to interpolate,
        each of them is a range of its own, with both ends the same."""
        known = self.wavelengths_nm
        if len(known) < FEWEST_TO_INTERPOLATE:
            return [(nm, nm) for nm in known]
        bands = self.fit.get("interpolation", {}).get("bands") or [
            {"um": [known[0] / 1000.0, known[-1] / 1000.0]}
        ]
        joined: list[tuple[float, float]] = []
        for low, high in sorted((1000.0 * b["um"][0], 1000.0 * b["um"][1]) for b in bands):
            if joined and low <= joined[-1][1] + 1e-3:
                joined[-1] = (joined[-1][0], max(high, joined[-1][1]))
            else:
                joined.append((low, high))
        return joined

    @property
    def scan_mirror_in_front_mm(self) -> float | None:
        """How far in front of the body a scan lens's mirror belongs: as the file says, or where
        the maker's file has its stop, the input plane. None for any other kind of lens."""
        if self.scan_mirror_distance_mm is not None:
            return self.scan_mirror_distance_mm
        if self.kind == SCAN_LENS and self.body_front_mm > 0:
            return self.body_front_mm
        return None

    @property
    def source_file(self) -> str:
        """The name of the maker's file that was sampled."""
        return str(self.fit["source"].get("archive", ""))

    @property
    def opticstudio(self) -> str:
        """The version of OpticStudio that traced the rays."""
        return str(self.fit["source"].get("opticstudio", ""))

    @property
    def text_about(self) -> str:
        """``description``, or where there is none a sentence made from the fit."""
        if self.description:
            return self.description
        ranges = " and ".join(
            f"{low:.0f}-{high:.0f}" for low, high in self._ranges_covered(joined_few=True)
        )
        return (
            f"{self.full_name} as a black box: a fit to rays OpticStudio {self.opticstudio} traced "
            f"through the {self.maker} file {self.source_file}, within a {self.fit_radius_mm:g} mm "
            f"beam radius and {ranges} nm."
        )

    def _ranges_covered(self, joined_few: bool) -> list[tuple[float, float]]:
        """``wavelength_ranges_nm``, with a few single wavelengths as one range from the first to
        the last."""
        ranges = self.wavelength_ranges_nm
        if joined_few and len(self.wavelengths_nm) < FEWEST_TO_INTERPOLATE:
            return [(ranges[0][0], ranges[-1][1])]
        return ranges

    def worst_error(self, name: str) -> float | None:
        """The largest error against Zemax that the fit records anywhere: ``image_max_mm`` (where
        a ray meets the image) or ``path_max_waves``. None if it records none."""
        source = self.fit["source"]
        checks = [
            *(entry["fit_error"].get("sampled") for entry in self.fit["wavelengths"]),
            source.get("interpolation_leave_one_out"),
            source.get("interpolation_band_edges"),
            source.get("zemax_reference_rays"),
            source.get("zemax_wide_reference_rays"),
        ]
        return max(_every(checks, name), default=None)


def _every(value: Any, name: str) -> list[float]:
    """Every number called ``name`` in ``value``, however deep."""
    if isinstance(value, list):
        return [number for each in value for number in _every(each, name)]
    if not isinstance(value, dict):
        return []
    here = [value[name]] if is_number(value.get(name)) else []
    return here + _every(list(value.values()), name)


def focus_side_of(fit: dict[str, Any]) -> str:
    """Which side the lens focuses parallel light on, from the fit: "output", where the light
    comes out, or "none": the lens spreads the light, leaves it parallel, or focuses inside itself.
    """
    entry = fit["wavelengths"][len(fit["wavelengths"]) // 2]["paraxial"]
    behind_mm = entry["back_focal_point_z_mm"] - fit["geometry"]["output_plane_z_mm"]
    focuses = entry["effective_focal_length_mm"] > 0 and 0 < behind_mm < FARTHEST_FOCUS_MM
    return "output" if focuses else "none"


# ------------------------------------------------------------------ reading


def read_white_box(path: str | Path) -> WhiteBox:
    """Read and check a ``.raycrafter-whitebox`` file.

    Fields that are not known are passed over, so that a file of a newer minor version can be
    read. Nothing in the file is run.

    Raises
    ------
    WhiteBoxError
        If the file is missing, damaged, too new, or has a field that is missing or wrong; the
        message names the file and says which and why.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise WhiteBoxError(f"There is no file {path}.") from error
    except (OSError, UnicodeDecodeError) as error:
        raise WhiteBoxError(f"{path.name} cannot be read as text. Is it damaged?") from error
    try:
        content = json.loads(text, parse_constant=_no_such_number)
    except (json.JSONDecodeError, RecursionError) as error:
        raise WhiteBoxError(
            f"{path.name} is damaged or not a white box: it is not valid JSON ({error})."
        ) from error
    try:
        return white_box_from_dict(content)
    except WhiteBoxError as error:
        raise WhiteBoxError(f"{path.name}: {error}") from error


def _no_such_number(name: str) -> None:
    raise WhiteBoxError(f"The file holds {name}, which is not a number. It is damaged.")


def white_box_from_dict(content: Any) -> WhiteBox:
    """Check the content of a white box file (``read_white_box``) and make the ``WhiteBox``."""
    _check_version(content)
    fields: dict[str, Any] = {
        name: _text(content, name, required=True) for name in ("maker", "part_number", "kind")
    }
    if fields["kind"] not in KINDS:
        raise WhiteBoxError(f'"kind" is {fields["kind"]!r}: it must be one of {", ".join(KINDS)}.')
    fields |= {name: _text(content, name) for name in TEXTS}
    fields |= {name: _number(content, name) for name in POSITIVE}
    fields |= {name: _number(content, name, zero=True) for name in ZERO_OR_MORE}

    sides = _object(content, "sides")
    fields["input_side"], fields["output_side"] = _text(sides, "input"), _text(sides, "output")
    fields["focus_side"] = _text(sides, "focus")
    if fields["focus_side"] not in ("", *FOCUS_SIDES):
        raise WhiteBoxError(f'"focus" in "sides" must be one of {", ".join(FOCUS_SIDES)}.')

    fields["transmission"] = _transmission(content)
    same = content.get("same_optics_as") or []
    if not isinstance(same, list) or not all(isinstance(name, str) and name for name in same):
        raise WhiteBoxError('"same_optics_as" must be a list of names, each maker and part number.')
    fields["same_optics_as"] = tuple(same)

    housing = content.get("housing")
    if housing is not None:
        try:
            fields["housing"] = housing_from_dict(housing, refuse_unknown=False)
        except HousingError as error:
            raise WhiteBoxError(f"the housing is wrong. {error}") from error
        behind = housing.get("ends_behind_output_plane_mm")
        if behind is not None and not is_number(behind):
            raise WhiteBoxError('"ends_behind_output_plane_mm" of the housing must be a number.')
        fields["housing_ends_behind_mm"] = float(behind or 0.0)

    made = _object(content, "made_from")
    files = made.get("maker_files") or []
    if not isinstance(files, list) or not all(isinstance(each, dict) for each in files):
        raise WhiteBoxError('"maker_files" must be a list of names, each with its sha256.')
    fields["maker_files"] = tuple(
        MakerFile(_text(each, "name", required=True), _text(each, "sha256")) for each in files
    )
    fields["made_with"], fields["made_on"] = _text(made, "tool"), _text(made, "date")
    fields["verdict"] = _text(made, "verdict")
    if fields["verdict"] not in ("", *VERDICTS):
        raise WhiteBoxError(f'"verdict" must be one of {", ".join(VERDICTS)}.')

    _check_fit(content.get("fit"))
    return WhiteBox(fit=content["fit"], **fields)


def _check_version(content: Any) -> None:
    """Refuse what is not a white box, or has a newer major version."""
    if not isinstance(content, dict) or content.get("format") != FORMAT_NAME:
        found = content.get("format") if isinstance(content, dict) else None
        hint = ""
        if found == FIT_FORMAT:
            hint = " It is a fit on its own: whitebox-maker build makes a white box from it."
        raise WhiteBoxError(f'this is not a white box ("format" is not "{FORMAT_NAME}").{hint}')
    version = content.get("version")
    match = re.fullmatch(r"(\d{1,6})\.(\d{1,6})", version) if isinstance(version, str) else None
    if match is None:
        raise WhiteBoxError(f'"version" is {version!r}: it must be text like "{MAJOR}.{MINOR}".')
    if int(match[1]) != MAJOR:
        raise WhiteBoxError(
            f"this file is version {version}, and only version {MAJOR} can be read here. "
            "Get a newer version of the program you are opening it with."
        )


def _object(content: dict[str, Any], name: str) -> dict[str, Any]:
    """An optional part of the file in curly brackets; empty if it is missing."""
    value = content.get(name)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise WhiteBoxError(f'"{name}" must be inside curly brackets.')
    return value


def _text(content: dict[str, Any], name: str, required: bool = False) -> str:
    value = content.get(name)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        what = "is missing or empty" if required and not value else "must be text"
        raise WhiteBoxError(f'"{name}" {what}.')
    return value


def _number(content: dict[str, Any], name: str, zero: bool = False) -> float | None:
    value = content.get(name)
    if value is None:
        return None
    if not is_number(value) or value < 0 or (value == 0 and not zero):
        least = "0 or more" if zero else "more than 0"
        raise WhiteBoxError(f'"{name}" is {value!r}: it must be a number, {least}.')
    return float(value)


def _transmission(content: dict[str, Any]) -> Transmission | None:
    table = _object(content, "transmission")
    if not table:
        return None
    wavelengths, values = table.get("wavelengths_nm"), table.get("values")
    if not _numbers(wavelengths) or not _numbers(values) or len(wavelengths) != len(values):
        raise WhiteBoxError(
            '"transmission" needs "wavelengths_nm" and "values", two lists of numbers of the '
            "same length."
        )
    if any(b <= a for a, b in zip(wavelengths, wavelengths[1:])):
        raise WhiteBoxError('the wavelengths of "transmission" must go from short to long.')
    if min(values) < 0 or max(values) > 1:
        raise WhiteBoxError('the values of "transmission" are shares of the light, from 0 to 1.')
    return Transmission(
        tuple(map(float, wavelengths)), tuple(map(float, values)), _text(table, "source")
    )


def _numbers(values: Any, count: int | None = None) -> bool:
    """Whether ``values`` is a list of finite numbers, not empty (or exactly ``count`` long)."""
    if not isinstance(values, list) or not all(is_number(value) for value in values):
        return False
    return len(values) == count if count is not None else bool(values)


def _check_fit(fit: Any) -> None:
    """Check that a fit has every number that tracing with it needs (``FORMAT.md``)."""
    if not isinstance(fit, dict) or fit.get("format") != FIT_FORMAT:
        raise WhiteBoxError(f'"fit" is missing, or is not of the format "{FIT_FORMAT}".')
    if fit.get("version") not in FIT_VERSIONS:
        raise WhiteBoxError(
            f"its fit is version {fit.get('version')!r}, which is not known here. Get a newer "
            "version of the program you are opening it with."
        )
    domain, geometry = fit.get("domain"), fit.get("geometry")
    if (
        not isinstance(domain, dict)
        or not _numbers([domain.get("radius_mm"), domain.get("sine")])
        or domain["radius_mm"] <= 0
        or not 0 < domain["sine"] < 1
    ):
        raise WhiteBoxError('the "domain" of the fit is damaged.')
    planes = ("lens_front_z_mm", "output_plane_z_mm", "image_z_mm")
    if (
        not isinstance(geometry, dict)
        or not _numbers([geometry.get(name) for name in planes])
        or geometry["output_plane_z_mm"] <= geometry["lens_front_z_mm"]
    ):
        raise WhiteBoxError('the "geometry" of the fit is damaged.')
    if not isinstance(fit.get("source"), dict):
        raise WhiteBoxError('the "source" of the fit is missing.')

    entries = fit.get("wavelengths")
    if not isinstance(entries, list) or not entries:
        raise WhiteBoxError("the fit has no wavelengths.")
    orders = set()
    before_um = 0.0
    for entry in entries:
        um = entry.get("um") if isinstance(entry, dict) else None
        if not is_number(um) or um <= before_um:
            raise WhiteBoxError("the wavelengths of the fit are damaged, or not in order.")
        before_um = um
        orders.add(_check_wavelength(entry, f"the fit at {1000 * um:g} nm"))
    if len(orders) > 1:
        raise WhiteBoxError("the fit mixes polynomials of different orders. It is damaged.")
    _check_bands(fit, entries[0]["um"], entries[-1]["um"])


def _check_wavelength(entry: dict[str, Any], where: str) -> int:
    """Check one wavelength of a fit; return the order of its polynomials."""
    tables = {}
    for name in ("transfer", "clipping"):
        table = entry.get(name)
        order = table.get("order") if isinstance(table, dict) else None
        if type(order) is not int or not 0 <= order <= HIGHEST_ORDER:
            raise WhiteBoxError(f'{where} has no usable "{name}".')
        tables[name] = (table, math.comb(order + 3, 3))
    transfer, terms = tables["transfer"]
    clipping, clipping_terms = tables["clipping"]
    for table, name, count in (
        (transfer, "position", 2 * terms),
        (transfer, "direction", 2 * terms),
        (transfer, "path", terms),
        (clipping, "coefficients", clipping_terms),
        (clipping, "floor", 3),
    ):
        if not _numbers(table.get(name), count):
            raise WhiteBoxError(f'{where} is damaged: "{name}" must be {count} numbers.')
    paraxial = entry.get("paraxial")
    if not isinstance(paraxial, dict) or not _numbers(
        [paraxial.get("effective_focal_length_mm"), paraxial.get("back_focal_point_z_mm")]
    ):
        raise WhiteBoxError(f"{where} lacks its focal length.")
    if not isinstance(entry.get("fit_error"), dict):
        raise WhiteBoxError(f'{where} lacks "fit_error".')
    return transfer["order"]


def _check_bands(fit: dict[str, Any], shortest_um: float, longest_um: float) -> None:
    """Check the separate wavelength bands of a fit of version 2."""
    if (fit["version"] == 2) != ("interpolation" in fit):
        raise WhiteBoxError("the fit's version does not go with its wavelength bands.")
    if fit["version"] == 1:
        return
    block = fit["interpolation"]
    bands = block.get("bands") if isinstance(block, dict) else None
    good = isinstance(bands, list) and bool(bands)
    before_um = 0.0
    for band in bands if good else []:
        good = (
            good
            and isinstance(band, dict)
            and _numbers(band.get("um"), 2)
            and before_um <= band["um"][0] < band["um"][1]
            and shortest_um - 1e-6 <= band["um"][0]
            and band["um"][1] <= longest_um + 1e-6
            and _numbers(band.get("powers"))
        )
        if not good:
            break
        before_um = band["um"][1]
    if not good:
        raise WhiteBoxError("the wavelength bands of the fit are damaged.")


# ------------------------------------------------------------------ writing


def file_name(maker: str, part_number: str) -> str:
    """``<Maker>_<Part>.raycrafter-whitebox``, with a hyphen for each space and for what a file
    name cannot hold."""
    clean = [re.sub(r"[^\w.+()-]+", "-", each.strip()).strip("-.") for each in (maker, part_number)]
    return "_".join(clean) + SUFFIX


def as_dict(box: WhiteBox) -> dict[str, Any]:
    """The content of a white box's file: only the fields that say something, the fit last."""
    content: dict[str, Any] = {
        "format": FORMAT_NAME,
        "version": f"{MAJOR}.{MINOR}",
        "maker": box.maker,
        "part_number": box.part_number,
        "kind": box.kind,
    }
    for name in TEXTS:
        content[name] = getattr(box, name) or None
    content["sides"] = {
        "input": box.input_side,
        "output": box.output_side,
        "focus": box.focus_side,
    }
    for name in (*POSITIVE, *ZERO_OR_MORE):
        content[name] = getattr(box, name)
    if box.transmission is not None:
        content["transmission"] = {
            "wavelengths_nm": list(box.transmission.wavelengths_nm),
            "values": list(box.transmission.values),
            "source": box.transmission.source,
        }
    content["same_optics_as"] = list(box.same_optics_as) or None
    if box.housing is not None:
        housing = box.housing.as_dict()
        sections = housing.pop("sections")
        content["housing"] = housing | {
            "ends_behind_output_plane_mm": box.housing_ends_behind_mm,
            "sections": sections,
        }
    content["made_from"] = {
        "maker_files": [{"name": f.name, "sha256": f.sha256} for f in box.maker_files],
        "tool": box.made_with,
        "date": box.made_on,
        "verdict": box.verdict or None,
    }
    content["fit"] = box.fit
    return {name: value for name, value in content.items() if value is not None}


def to_text(box: WhiteBox) -> str:
    """The text of the file: a field to a line, and lists of numbers on one line each."""
    return _laid_out(as_dict(box), "") + "\n"


def _laid_out(value: Any, indent: str) -> str:
    """JSON with objects opened out, and anything without one inside kept on a line."""
    inner = indent + " "
    if isinstance(value, dict) and (_holds_objects(value) or len(json.dumps(value)) > 160):
        items = [f"{inner}{json.dumps(k)}: {_laid_out(v, inner)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + f"\n{indent}}}"
    if isinstance(value, list) and any(isinstance(each, dict) for each in value):
        items = [inner + _laid_out(each, inner) for each in value]
        return "[\n" + ",\n".join(items) + f"\n{indent}]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _holds_objects(value: dict[str, Any]) -> bool:
    return any(isinstance(each, (dict, list)) for each in value.values())


def write_white_box(box: WhiteBox, path: str | Path) -> None:
    """Write a white box, and read it back to be sure that it is whole.

    Raises
    ------
    WhiteBoxError
        If it holds a path of this computer, or could not be read again. Nothing is then written.
    """
    text = to_text(box)
    found = path_on_a_computer(as_dict(box))
    if found:
        raise WhiteBoxError(
            f"{found!r} is the path of a file on a computer. A white box is passed on to others: "
            "take it out, or give the file's name only."
        )
    if white_box_from_dict(json.loads(text)) != box:
        raise WhiteBoxError("the white box does not read back as it was. Please report this.")
    path = Path(path)
    unfinished = path.with_name(path.name + ".part")
    unfinished.write_text(text, encoding="utf-8", newline="\n")
    unfinished.replace(path)


def path_on_a_computer(value: Any) -> str:
    """The first text in ``value`` that holds a path of someone's computer; "" if none does."""
    if isinstance(value, str):
        return value if re.search(r"[A-Za-z]:\\|\\\\\w|/(Users|home|root)/|file://", value) else ""
    if isinstance(value, dict):
        value = [*value, *value.values()]
    if isinstance(value, list):
        return next((found for each in value if (found := path_on_a_computer(each))), "")
    return ""
