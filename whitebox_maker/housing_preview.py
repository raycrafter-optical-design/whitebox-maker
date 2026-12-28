"""A picture of a housing's outline over the cross-section of the STEP body it was read from."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from whitebox_maker.housing import Housing, Section
from whitebox_maker.housing_step import Profile, cross_section

FILLS = {"silver": "#e4e3dd", "graphite": "#a9adb6", "blue": "#bcdcf5", None: "#eeeeee"}
BAND_FILL = "#c4766a"
OUTLINE = "#382719"
BODY = "#1668c4"


def marks(section: Section) -> list[tuple[list, list]]:
    """Lines along a knurl, or short ticks of a scale, spaced evenly round the barrel."""
    radius = (section.start_radius_mm + section.end_radius_mm) / 2
    length = section.end_mm - section.start_mm
    if section.marking == "knurl":
        angles = np.radians(np.arange(-80, 81, 8))
        span = [section.start_mm + 0.15 * length, section.end_mm - 0.15 * length]
    elif section.marking == "scale":
        angles = np.radians(np.arange(-75, 76, 10))
        span = [section.start_mm, section.start_mm + 0.35 * length]
    else:
        return []
    return [(span, [radius * np.sin(angle)] * 2) for angle in angles]


def draw_on(axes, housing: Housing, profile: Profile | None = None, flipped: bool = False) -> None:
    """Draw a housing on matplotlib axes, end A at the left.

    Parameters
    ----------
    axes : matplotlib.axes.Axes
        Where to draw.
    housing : Housing
        The outline.
    profile : Profile, optional
        What was measured, whose body's cross-section is drawn over the outline.
    flipped : bool
        True if ``housing`` has been turned end for end since it was measured.
    """
    from matplotlib.collections import LineCollection

    for section in housing.sections:
        z = [section.start_mm, section.end_mm]
        radius = np.array([section.start_radius_mm, section.end_radius_mm])
        fill = BAND_FILL if section.band else FILLS[housing.colour]
        axes.fill_between(z, -radius, radius, color=fill, linewidth=0)
        for z_mm, y_mm in marks(section):
            axes.plot(z_mm, y_mm, color="#6b6b6b", lw=0.5)
        for end, size in zip(z, radius):
            axes.plot([end, end], [-size, size], color=OUTLINE, lw=0.4, alpha=0.5)
        for side in (1, -1):
            axes.plot(z, side * radius, color=OUTLINE, lw=1.4)
    for before, after in zip(housing.sections, housing.sections[1:]):
        for side in (1, -1):
            step = [side * before.end_radius_mm, side * after.start_radius_mm]
            axes.plot([after.start_mm] * 2, step, color=OUTLINE, lw=1.4)
    for end, radius in (
        (0.0, housing.sections[0].start_radius_mm),
        (housing.length_mm, housing.sections[-1].end_radius_mm),
    ):
        axes.plot([end, end], [-radius, radius], color=OUTLINE, lw=1.4)

    if profile is not None:
        pieces = cross_section(profile.mesh)
        if flipped:
            pieces[:, :, 0] = profile.length_mm - pieces[:, :, 0]
        axes.add_collection(LineCollection(pieces, colors=BODY, linewidths=0.6, zorder=3))


def draw(
    housing: Housing,
    path: str | Path,
    profile: Profile | None = None,
    flipped: bool = False,
    ends: tuple[str, str] = ("end A", "end B"),
) -> None:
    """Write the picture to a PNG or SVG file (the kind is taken from the name).

    Parameters are those of :func:`draw_on`, ``path``, the file to write, and ``ends``, what to
    call the two ends.
    """
    from matplotlib.figure import Figure

    radius = housing.widest_diameter_mm / 2
    length = housing.length_mm
    width = 9.0
    height = max(3.0, width * 2.5 * radius / (1.3 * length) + 1.0)
    figure = Figure(figsize=(width, min(height, 11.0)), layout="constrained")
    axes = figure.subplots()
    draw_on(axes, housing, profile, flipped)
    axes.set_aspect("equal")
    axes.set_xlim(-0.15 * length, 1.15 * length)
    axes.set_ylim(-1.15 * radius, 1.35 * radius)
    for end, label, side in ((0.0, ends[0], "right"), (length, ends[1], "left")):
        offset = -0.02 * length if side == "right" else 0.02 * length
        axes.text(end + offset, 0, label, ha=side, va="center", fontsize=11, fontweight="bold")
    subtitle = "black: outline"
    if profile is not None:
        subtitle += "; blue: the STEP body cut through the axis"
    axes.set_title(
        f"length {length:.2f} mm, widest diameter {housing.widest_diameter_mm:.2f} mm\n{subtitle}",
        fontsize=10,
    )
    axes.set_xlabel(f"mm from {ends[0]}")
    axes.set_ylabel("mm")
    figure.savefig(path, dpi=130)
