"""One page that shows a finished white box: the lens on a bench, light through it, its numbers.

    whitebox-maker show <file>.raycrafter-whitebox

The rays are traced with the fit itself, so an end that is the wrong way round, or a housing in
the wrong place, can be seen at a glance.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from whitebox_maker import surrogate_file
from whitebox_maker.fit_blackbox import (
    IMAGE_LIMIT_MM,
    PATH_LIMIT_WAVES,
    RIM_LIMIT_PERCENT,
    worst_rim_percent,
)
from whitebox_maker.housing_outline import Housing, Section
from whitebox_maker.housing_preview import marks
from whitebox_maker.lens_rays import at_distance, middle_um, reach, sin_deg
from whitebox_maker.white_box_file import TUBE_LENS, WhiteBox

PAPER, INK, FAINT = "#fbf7ec", "#382719", "#7d6d58"
RAYS = ("#3f6f9e", "#b4531f", "#5c7f3a")  # light from below the axis, along it, from above
# A housing's colours: turning away, lit, plain (from the top: edge, lit, plain, edge)
TINTS = {
    "silver": ("#a5a59f", "#f4f3ee", "#d9d8d2"),
    "graphite": ("#666b76", "#c9ccd2", "#9499a3"),
    "blue": ("#6f9fcb", "#d8ecfb", "#a6cdee"),
    None: ("#aaa394", "#efebe0", "#d3cdbf"),
}
BAND_TINT = ("#7d3f34", "#c98276", "#a8584a")
PAGE_WIDTH_IN = 12.0
DRAWING_WIDTH_IN = 0.95 * PAGE_WIDTH_IN
TALLEST_IN = 4.8  # of the lens and its light on the page
ABOVE_PT, BELOW_PT = 50.0, 46.0  # room for the words over and under them, in points
RAYS_PER_BEAM = 5
FIELD_SHOWN = 0.6  # of the fit's largest angle, where the maker's own is not known
BEAM_SHOWN = 0.65  # of the fit's beam, where there is no stop: about the maker's own beam


def draw(box: WhiteBox, path: str | Path) -> None:
    """Write the page to a PNG file (or another kind that matplotlib writes, by its name)."""
    from matplotlib.figure import Figure

    scene = _Scene(box)
    drawing_in = scene.height / scene.mm_per_point / 72
    top_in, bottom_in = 0.95, 2.15 if box.notes else 1.9
    page_in = top_in + drawing_in + bottom_in
    figure = Figure(figsize=(PAGE_WIDTH_IN, page_in), facecolor=PAPER)

    name = box.name_in_lists
    figure.text(0.025, 1 - 0.2 / page_in, name, fontsize=min(22, 1100 / len(name)), color=INK,
                fontweight="bold", va="top")  # fmt: skip
    about = box.kind[:1].upper() + box.kind[1:]
    if box.name_in_lists != box.full_name:
        about += f"   ·   {box.full_name}"
    figure.text(0.025, 1 - 0.68 / page_in, about, fontsize=12, color=FAINT, va="top")

    axes = figure.add_axes(
        (0.025, bottom_in / page_in, DRAWING_WIDTH_IN / PAGE_WIDTH_IN, drawing_in / page_in),
        facecolor=PAPER,
    )
    axes.set_axis_off()
    axes.set_xlim(scene.left, scene.left + scene.width)
    axes.set_ylim(scene.bottom, scene.bottom + scene.height)
    scene.draw_on(axes)

    _numbers(figure, box, bottom_in / page_in, page_in)
    figure.savefig(path, dpi=150, facecolor=PAPER)


class _Scene:
    """The bench drawing: where everything is, in mm along the axis from the input plane."""

    def __init__(self, box: WhiteBox) -> None:
        self.box = box
        self.fit = surrogate_file.from_dict(box.fit)
        front, back = self.fit.lens_front_z_mm, self.fit.output_plane_z_mm
        light = reach(self.fit)
        self.radius = box.drawn_radius_mm or max(light.widest_mm, 1.0)
        narrows = box.focus_side == "output" and box.kind != TUBE_LENS
        self.housing = box.housing or _plain_body(
            self.radius, back - front, max(0.6 * self.radius, light.back_mm) if narrows else None
        )
        behind = box.housing_ends_behind_mm if box.housing else 0.0
        self.housing_end = back + behind
        self.housing_start = self.housing_end - self.housing.length_mm
        self.focus = None
        if box.focus_side == "output":
            self.focus = self.fit.paraxial(middle_um(self.fit))["back_focal_point_z_mm"]

        begin = min(0.0, front, self.housing_start)
        end = max(self.housing_end, back, self.focus if self.focus is not None else 0.0)
        if self.focus is None:
            end += 0.6 * (back - front)
        self.light_from = begin - 0.13 * (end - begin)
        self.light_to = end
        room = 0.07 * (end - self.light_from)
        self.beams = [self._beam(share) for share in (-1.0, 0.0, 1.0)]
        heights = [np.abs(y).max() for beam in self.beams for _z, y in beam]
        self.tallest = max([self.housing.widest_diameter_mm / 2, *heights])

        # 1 mm is the same both ways, and as large as the page allows
        width = end + 1.3 * room - (self.light_from - room)
        self.width = max(width, 2 * self.tallest * DRAWING_WIDTH_IN / TALLEST_IN)
        self.left = self.light_from - room - 0.5 * (self.width - width)
        self.mm_per_point = self.width / (72 * DRAWING_WIDTH_IN)
        self.bottom = -self.tallest - BELOW_PT * self.mm_per_point
        self.height = self.tallest + ABOVE_PT * self.mm_per_point - self.bottom

    def _beam(self, share: float) -> list[tuple[np.ndarray, np.ndarray]]:
        """The rays of a parallel beam, as lines (z, y): each in front of the lens and behind it."""
        box, domain = self.box, self.fit.invariants
        largest = min(box.maker_field_deg or FIELD_SHOWN * box.fit_field_deg, box.fit_field_deg)
        radius = min(box.input_stop_radius_mm or BEAM_SHOWN * domain.radius_mm, domain.radius_mm)
        rays = np.zeros((RAYS_PER_BEAM, 4))
        rays[:, 1] = np.linspace(-radius, radius, RAYS_PER_BEAM)
        rays[:, 3] = share * min(sin_deg(largest), domain.sine)
        out, _path, good = self.fit.trace(rays, middle_um(self.fit))
        lines = []
        front, back = self.fit.lens_front_z_mm, self.fit.output_plane_z_mm
        for ray, leaving in zip(rays[good], out[good]):
            z = np.array([self.light_from, front])
            lines.append((z, np.array([at_distance(ray[None], each)[0] for each in z])))
            z = np.array([back, self.light_to])
            y = [at_distance(leaving[None], each - back)[0] for each in z]
            lines.append((z, np.array(y)))
        return lines

    def draw_on(self, axes: Any) -> None:
        """Draw the light, the lens over it, and the words."""
        ends = [self.light_from, self.light_to]
        axes.plot(ends, [0, 0], color=FAINT, lw=0.7, dashes=(8, 3, 2, 3), zorder=1)
        for beam, colour in zip(self.beams, RAYS):
            for z, y in beam:
                axes.plot(z, y, color=colour, lw=1.1, alpha=0.85, zorder=2, solid_capstyle="round")
        self._stop(axes)
        draw_housing(axes, self.housing, self.housing_start)
        self._name(axes)
        self._words(axes)

    def _stop(self, axes: Any) -> None:
        """The blades of a stop on the input plane."""
        opening = self.box.input_stop_radius_mm
        if opening is None:
            return
        outer = max(self.radius, 1.3 * opening)
        for side in (1, -1):
            axes.plot([0, 0], [side * opening, side * outer], color=INK, lw=3, zorder=3)

    def _name(self, axes: Any) -> None:
        """The name on the housing, and under it an arrow to the focus."""
        length = self.housing.length_mm
        middle = self.housing_start + length / 2
        points_per_mm = 1 / self.mm_per_point
        # The narrowest radius under the middle of the name
        under = np.linspace(0.2, 0.8, 25) * length
        room = float(self.housing.radius_at(under).min())
        name = self.box.part_number
        size = min(0.8 * length * points_per_mm / (0.66 * len(name)),
                   0.55 * room * points_per_mm, 30.0)  # fmt: skip
        axes.text(middle, 0.18 * room, name, ha="center", va="center", fontsize=size, color=INK,
                  alpha=0.8, zorder=8, fontweight="bold")  # fmt: skip
        if self.focus is None:
            return
        reach_mm = 0.27 * length
        axes.annotate(
            "",
            xy=(middle + reach_mm, -0.42 * room),
            xytext=(middle - reach_mm, -0.42 * room),
            arrowprops={"arrowstyle": "-|>", "color": INK, "lw": 1.6, "alpha": 0.8,
                        "mutation_scale": 14, "shrinkA": 0, "shrinkB": 0},
            zorder=8,
        )  # fmt: skip
        axes.text(middle, -0.5 * room, "to the focus", ha="center", va="top", color=INK, zorder=8,
                  fontsize=min(max(0.45 * size, 5.5), 10.0), alpha=0.8)  # fmt: skip

    def _words(self, axes: Any) -> None:
        """Where light comes in, where it goes, and how far things are apart."""
        box, high = self.box, self.tallest + 28 * self.mm_per_point
        axes.text(self.left, high, "Light goes in here  →", fontsize=11, color=INK, va="bottom",
                  fontweight="bold")  # fmt: skip
        axes.text(self.left, high, f"the {box.input_side} side", fontsize=10, color=FAINT, va="top")
        right = self.left + self.width
        axes.text(right, high, "→  and comes out here", fontsize=11, color=INK, va="bottom",
                  ha="right", fontweight="bold")  # fmt: skip
        axes.text(right, high, f"the {box.output_side} side", fontsize=10, color=FAINT, va="top",
                  ha="right")  # fmt: skip

        mirror_mm = box.scan_mirror_in_front_mm
        if mirror_mm is not None:
            self._plane(axes, self.fit.lens_front_z_mm - mirror_mm,
                        f"scan mirror,\n{mirror_mm:.1f} mm in front")  # fmt: skip
        if self.focus is not None:
            behind = self.focus - self.fit.output_plane_z_mm
            self._plane(axes, self.focus, f"focus,\n{behind:.1f} mm behind")

    def _plane(self, axes: Any, z: float, text: str) -> None:
        """A plane across the axis, with words under it, kept inside the page."""
        low, high = (side * (self.tallest + 6 * self.mm_per_point) for side in (-1, 1))
        axes.plot([z, z], [low, high], color=FAINT, lw=1, ls=(0, (4, 3)), zorder=1)
        margin = 0.055 * self.width
        at = float(np.clip(z, self.left + margin, self.left + self.width - margin))
        axes.text(
            at, low - 3 * self.mm_per_point, text, fontsize=9.5, color=FAINT, ha="center", va="top"
        )


def _plain_body(radius_mm: float, length_mm: float, end_radius_mm: float | None) -> Housing:
    """A body for a lens without a housing: a tube, or with ``end_radius_mm`` one that narrows
    towards the focus, no further than the light that comes out."""
    end_mm = min(end_radius_mm or radius_mm, radius_mm)
    return Housing(
        (
            Section(0.0, 0.7 * length_mm, radius_mm, radius_mm),
            Section(0.7 * length_mm, length_mm, radius_mm, end_mm),
        )
    )


def draw_housing(axes: Any, housing: Housing, start_mm: float) -> None:
    """Draw a housing as a round thing lit from above, its end A at ``start_mm``."""
    from matplotlib.colors import LinearSegmentedColormap

    def shades(tint: tuple[str, str, str]) -> Any:
        edge, lit, plain = tint
        stops = [(0.0, edge), (0.35, plain), (0.7, lit), (1.0, edge)]
        return LinearSegmentedColormap.from_list("housing", stops)

    body, paint = shades(TINTS[housing.colour]), shades(BAND_TINT)
    across = np.linspace(-1.0, 1.0, 81)
    line = {"color": INK, "solid_capstyle": "round", "zorder": 6}
    before = 0.0
    for section in housing.sections:
        z = start_mm + np.array([section.start_mm, section.end_mm])
        radius = np.array([section.start_radius_mm, section.end_radius_mm])
        height = across[:, None] * radius[None, :]
        shade = np.repeat(0.5 * (across[:, None] + 1.0), 2, axis=1)
        axes.pcolormesh(np.tile(z, (len(across), 1)), height, shade, shading="gouraud",
                        cmap=paint if section.band else body, vmin=0, vmax=1, zorder=5)  # fmt: skip
        for z_mm, y_mm in marks(section):
            axes.plot(start_mm + np.array(z_mm), y_mm, color=INK, lw=0.5, alpha=0.45, zorder=6)
        axes.plot([z[0], z[0]], [-radius[0], radius[0]], lw=0.6, alpha=0.5, **line)
        for side in (1, -1):
            axes.plot(z, side * radius, lw=1.4, **line)
            axes.plot([z[0], z[0]], [side * before, side * radius[0]], lw=1.4, **line)
        before = radius[1]
    end = start_mm + housing.length_mm
    axes.plot([end, end], [-before, before], lw=1.4, **line)


def _numbers(figure: Any, box: WhiteBox, top: float, page_in: float) -> None:
    """The main numbers under the drawing, the errors against Zemax, and where it came from."""
    from matplotlib.lines import Line2D

    figure.add_artist(Line2D([0.025, 0.975], [top] * 2, color=FAINT, lw=0.8))
    ranges = box.wavelength_ranges_nm
    waves = [f"{low:g} – {high:g}" if high > low else f"{low:g}" for low, high in ranges]
    single = len(ranges) == len(box.wavelengths_nm)
    waves_text, waves_note = (
        f"{', '.join(waves)} nm",
        "only these" if single else "and any in between",
    )
    if single and len(waves) > 4:
        waves_text = f"{waves[0]} – {waves[-1]} nm"
        waves_note = f"only {len(waves)} wavelengths, none in between"
    field_note = "maker's own not stated"
    if box.maker_field_deg:
        field_note = f"the maker's file goes to {box.maker_field_deg:g}°"
    beam_note = "with any walk off the middle"
    if box.input_stop_radius_mm:
        beam_note = f"stopped at {2 * box.input_stop_radius_mm:g} mm"
    tiles = [
        ("Focal length", _focal_length(box), f"at {1000 * box.middle['um']:g} nm"),
        ("Wavelengths", waves_text, waves_note),
        ("Widest field", f"± {box.fit_field_deg:.3g}°", field_note),
        ("Widest beam", f"{2 * box.fit_radius_mm:.3g} mm", beam_note),
        ("Lens", f"{box.body_length_mm:.1f} mm long", _size_note(box)),
    ]
    lefts = (0.025, 0.185, 0.435, 0.625, 0.805)
    for left, (label, value, note) in zip(lefts, tiles):
        for text, down_in, size, colour, weight in (
            (label, 0.18, 9.5, FAINT, "normal"),
            (value, 0.40, 14 if len(value) < 24 else 10.5, INK, "bold"),
            (note, 0.72, 9, FAINT, "normal"),
        ):
            figure.text(left, top - down_in / page_in, text, fontsize=size, color=colour,
                        fontweight=weight, va="top")  # fmt: skip

    figure.add_artist(Line2D([0.025, 0.975], [top - 1.07 / page_in] * 2, color=FAINT, lw=0.4))
    verdict = {
        "pass": ("PASS: within the limits", "#47682c"),
        "fail": ("FAIL: too far from Zemax", "#a03020"),
        "": ("no verdict in the file", FAINT),
    }[box.verdict]
    figure.text(0.025, top - 1.2 / page_in, verdict[0], fontsize=12, fontweight="bold",
                color=verdict[1], va="top")  # fmt: skip
    figure.text(0.285, top - 1.22 / page_in, "Worst errors against Zemax:  " + _errors(box),
                fontsize=10.5, color=INK, va="top")  # fmt: skip
    figure.text(0.285, top - 1.42 / page_in, _rim(box), fontsize=9, color=FAINT, va="top")
    origin = [
        f"Rays traced by OpticStudio {box.opticstudio}" if box.opticstudio else "",
        f"through {box.source_file}" if box.source_file else "",
        f"made with {box.made_with}, {box.made_on}" if box.made_with else "",
    ]
    figure.text(0.025, top - 1.62 / page_in, _shortened(",  ".join(filter(None, origin)), 150),
                fontsize=9, color=FAINT, va="top")  # fmt: skip
    if box.notes:
        figure.text(0.025, top - 1.88 / page_in, "Note: " + _shortened(box.notes, 150),
                    fontsize=9, color=FAINT, va="top")  # fmt: skip


def _focal_length(box: WhiteBox) -> str:
    return "none" if box.focus_side == "none" else f"{box.focal_length_mm:.2f} mm"


def _size_note(box: WhiteBox) -> str:
    if box.housing is None:
        return "no housing in the file"
    return f"housing {box.housing.length_mm:.1f} mm, Ø {box.housing.widest_diameter_mm:.1f} mm"


def _errors(box: WhiteBox) -> str:
    """The worst errors, each beside the most that is allowed."""
    parts = []
    image, path = box.worst_error("image_max_mm"), box.worst_error("path_max_waves")
    if image is not None:
        parts.append(f"{_error(1000 * image, 1000 * IMAGE_LIMIT_MM)} µm at the image")
    if path is not None:
        parts.append(f"{_error(path, PATH_LIMIT_WAVES)} waves of path")
    limits = f"  (limits {1000 * IMAGE_LIMIT_MM:g} and {PATH_LIMIT_WAVES:g})"
    return ",  ".join(parts) + limits if parts else "not recorded"


def _rim(box: WhiteBox) -> str:
    """How well the fit knows where the lens stops light."""
    share = worst_rim_percent(surrogate_file.from_dict(box.fit))
    return (
        f"Where the lens stops light: {share:.2g} % of the test rays, close to its edge, on the "
        f"wrong side  (limit {RIM_LIMIT_PERCENT:g})"
    )


def _error(value: float, limit: float) -> str:
    """An error; one far below its limit only as that, as its digits say nothing more."""
    return f"{value:.2g}" if value > 0.01 * limit else f"under {0.01 * limit:g}"


def _shortened(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1].rsplit(" ", 1)[0] + " …"
