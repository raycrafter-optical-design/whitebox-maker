"""Rays through a fit, for the picture of a lens and for how it sits in its housing."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from whitebox_maker.housing_outline import Housing
from whitebox_maker.surrogate_file import Surrogate

FAN = 61  # heights, and as many angles, of the rays tried across a section of the lens
# A housing is taken to be the other way round only where the rays fit it so much better (mm)
CLEARLY_MM = 1.5


@dataclass(frozen=True)
class Reach:
    """How far from the axis (mm) the light that gets through the lens is where it enters the
    body and where it leaves it."""

    front_mm: float
    back_mm: float

    @property
    def widest_mm(self) -> float:
        """The larger of the two."""
        return max(self.front_mm, self.back_mm)


def middle_um(fit: Surrogate) -> float:
    """The fit's middle wavelength."""
    return fit.wavelengths[len(fit.wavelengths) // 2].um


def reach(fit: Surrogate, largest_deg: float | None = None) -> Reach:
    """Where the outermost rays that get through are, at the middle wavelength.

    Parameters
    ----------
    fit : Surrogate
        The lens.
    largest_deg : float, optional
        Leave out light at larger angles than this (default: all that was fitted).
    """
    domain = fit.invariants
    sine = domain.sine if largest_deg is None else min(domain.sine, sin_deg(largest_deg))
    heights = np.linspace(-domain.radius_mm, domain.radius_mm, FAN)
    sines = np.linspace(-sine, sine, FAN)
    rays = np.array([[0.0, y, 0.0, m] for y in heights for m in sines])
    out, _path, good = fit.trace(rays, middle_um(fit))
    if not good.any():
        return Reach(0.0, 0.0)
    at_front = at_distance(rays[good], fit.lens_front_z_mm)
    return Reach(float(np.abs(at_front).max()), float(np.abs(out[good, 1]).max()))


def at_distance(rays: np.ndarray, distance_mm: float) -> np.ndarray:
    """The height y of rays (n, 4: x, y, l, m) after ``distance_mm`` along the axis in air."""
    along = np.sqrt(1.0 - rays[:, 2] ** 2 - rays[:, 3] ** 2)
    return rays[:, 1] + distance_mm * rays[:, 3] / along


def sin_deg(angle_deg: float) -> float:
    """The sine of an angle in degrees."""
    return float(np.sin(np.radians(angle_deg)))


def outside_mm(housing: Housing, light: Reach) -> float:
    """By how much (mm, both ends together) the light is wider than the ends of a housing."""
    end_a, end_b = housing.sections[0].start_radius_mm, housing.sections[-1].end_radius_mm
    return max(0.0, light.front_mm - end_a) + max(0.0, light.back_mm - end_b)


def fits_somehow(housing: Housing, light: Reach) -> bool:
    """Whether the light fits through a housing one way round or the other."""
    return min(outside_mm(housing, light), outside_mm(housing.reversed(), light)) <= CLEARLY_MM


def light_enters_left(housing: Housing, light: Reach) -> bool | None:
    """Whether light goes in at a housing's first end, judged by which of its ends are wide
    enough for the rays; None if both ways round will do, or neither."""
    as_it_is, turned = outside_mm(housing, light), outside_mm(housing.reversed(), light)
    if abs(as_it_is - turned) < CLEARLY_MM or not fits_somehow(housing, light):
        return None
    return as_it_is < turned
