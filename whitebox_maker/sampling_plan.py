"""What to sample of a lens: worked out from its maker's file, from a few rays, and from what the
user asked for.

Everything here is arithmetic on plain numbers, so it is tested without OpticStudio.
``sample_blackbox`` reads the file, traces the few rays (``coarse_rays``) and follows the plan.
No lens is known by its name: the rules below are the same for all.

- **Wavelengths** (``wavelength_bands``): from the file's shortest to its longest, or as asked.
  Never beyond on the tool's own account: nothing in the file says that the lens may be used
  there, so it is for the user to ask.
- **Field** (``choose_field``): widened from the file's largest until the lens stops nearly all of
  its own beam, so that the whole of the fall-off is inside what the white box knows.
- **Beam** (``choose_beam``): wider than the file's own, as a beam walks between two scan mirrors
  and has wings, but not far beyond the widest ray that the lens passes.
- **Number of rays** (``ray_counts``): more in a wider domain.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

ZEMAX_MOST_WAVELENGTHS = 24
# Wavelengths. Two glasses, a crown and a dense flint, 200 mm thick, were interpolated from
# points spread as here, with each point left out in turn: 16 points a band are enough for either
# set of powers of ``fit_blackbox`` (one has 11), and more points help little.
FEWEST_SPREAD = 16
STEP_PER_UM = 0.06  # the mean step between points, in 1 / wavelength (1/um)
MOST_BANDS = 6
ONE_WAVELENGTH_SPAN_UM = 0.010  # a file that spans less is for one wavelength (a laser line)
NEAR = 0.1  # of the mean step: a point this close to a wavelength sampled anyway is left out

# Field and beam
ANGLE_STEP_DEG = 0.5
STOPPED_BELOW = 0.05  # the share of the lens's own beam at which widening stops
FIELD_CEILING_FACTOR = 3.0  # times the file's largest field
FIELD_CEILING_WITHOUT_ONE_DEG = 30.0  # for a file whose only field is on the axis
FIELD_CEILING_DEG = 45.0
WHOLE_BEAM = 0.99  # the share taken as "all of the beam passes"
CHIEF_PASSES = 0.60  # with this share passing, the ray through the middle of the pupil does too
BEAM_MARGIN_MM = 4.0  # added to the file's own beam radius, or
BEAM_FACTOR = 1.6  # times it, whichever is more
BEYOND_WIDEST_RAY = 1.25  # an overfilled lens: a beam up to this much wider stays in the domain
RADIUS_STEP_MM = 0.5
OWN_BEAM_RINGS, OWN_BEAM_ARMS = 8, 16
HEIGHTS = 64  # steps from the axis to the widest beam considered

# Rays per wavelength, in the usual domain (1.2 times the file's field, its beam radius + 3 mm).
# The number of rays that keeps them as close together goes as the square of field times radius.
FIT_RAYS = 25_000
TEST_RAYS = 5_000  # drawn separately, to measure the error of a fit
USUAL_FIELD_FACTOR, USUAL_MARGIN_MM = 1.2, 3.0
MOST_RAYS_FACTOR = 2.5  # more only takes longer: the fit has a few hundred unknowns

SECONDS_PER_MILLION_RAYS = 45.0  # measured in OpticStudio 24.1: 27 to 47
SECONDS_PER_RUN = 20.0


@dataclass(frozen=True)
class Asked:
    """What the user asked for; None where they left it to the tool."""

    from_nm: float | None = None
    to_nm: float | None = None
    include_nm: tuple[float, ...] = ()
    field_deg: float | None = None
    beam_mm: float | None = None  # diameter

    def check(self) -> None:
        """Raise ``ValueError`` for numbers that cannot be meant."""
        for option, nm in [
            ("--from-nm", self.from_nm),
            ("--to-nm", self.to_nm),
            *(("--include-nm", nm) for nm in self.include_nm),
        ]:
            if nm is not None and not 100.0 <= nm <= 20_000.0:
                raise ValueError(f"{option} {nm:g}: give the wavelength in nanometres, e.g. 920.")
        if self.from_nm and self.to_nm and self.from_nm > self.to_nm:
            raise ValueError("--from-nm is longer than --to-nm: swap them.")
        if self.field_deg is not None and not 0.0 < self.field_deg <= 80.0:
            raise ValueError(
                f"--field-deg {self.field_deg:g}: give the largest angle to the axis, in degrees."
            )
        if self.beam_mm is not None and not self.beam_mm > 0.0:
            raise ValueError(f"--beam-mm {self.beam_mm:g}: give the beam's diameter in mm.")


@dataclass(frozen=True)
class LensFile:
    """The numbers of a maker's file that a plan needs."""

    wavelengths_um: tuple[float, ...]
    beam_radius_mm: float
    # Angles to the axis (degrees) of its fields, or at which its scan mirrors send the light in;
    # only [0] if it has neither
    field_angles_deg: tuple[float, ...]

    @property
    def largest_field_deg(self) -> float:
        """The largest of the field angles, degrees."""
        return max(abs(angle) for angle in self.field_angles_deg)


@dataclass
class Plan:
    """What is to be sampled, and why. ``reasons`` has a sentence for each choice."""

    bands_um: list[list[float]]
    beam_radius_mm: float
    largest_field_deg: float
    field_angles_deg: list[float]  # the fields of the file (or standing for them) that are tested
    wide_fields_deg: list[dict[str, float]]  # tested too, near the edge of the domain
    fit_rays: int
    test_rays: int
    reasons: dict[str, str]
    # The share of the file's own beam that the lens passes, as [angle in degrees, share]
    passing: list[list[float]] = field(default_factory=list)
    # Filled in where the box refused wavelengths (``working_wavelengths``)
    wavelength_fall_back: dict[str, Any] | None = None
    remove_glass_behind_box: bool = False

    @property
    def domain(self) -> dict[str, float]:
        """The domain as ``info.json`` has it."""
        return {
            "pupil_radius_mm": self.beam_radius_mm,
            "largest_field_deg": self.largest_field_deg,
        }

    @property
    def band_names(self) -> list[str]:
        """A folder name for each band, such as ``400-612nm``."""
        return self.names_of_bands(self.bands_um)

    @staticmethod
    def names_of_bands(bands_um: Sequence[Sequence[float]]) -> list[str]:
        """``band_names``, also of a plan read back from ``info.json``."""
        return [f"{1000 * band[0]:.0f}-{1000 * band[-1]:.0f}nm" for band in bands_um]

    @property
    def seconds(self) -> float:
        """About how long the sampling takes."""
        wavelengths = sum(len(band) for band in self.bands_um)
        # Each ray is traced twice: to the front of the lens and to the back of the box
        millions = 2 * wavelengths * (self.fit_rays + self.test_rays) / 1e6
        return SECONDS_PER_RUN * len(self.bands_um) + SECONDS_PER_MILLION_RAYS * millions

    def as_dict(self) -> dict[str, Any]:
        """The plan as ``info.json`` and ``plan.json`` keep it."""
        return asdict(self) | {"about_seconds": round(self.seconds)}


# ---------------------------------------------------------------- wavelengths


def one_band(shortest: float, longest: float, always: Sequence[float]) -> list[float]:
    """The wavelengths (um, ascending) to sample from ``shortest`` to ``longest``: those of
    ``always`` that lie there, and points spread between the ends.

    The points crowd towards the ends (Chebyshev points in 1 / wavelength), which suits
    interpolation by a polynomial, and lie closer together in the blue, where the dispersion of
    glass is steepest.
    """
    span = 1 / shortest - 1 / longest
    count = max(FEWEST_SPREAD, math.ceil(span / STEP_PER_UM) + 1)
    middle = (1 / shortest + 1 / longest) / 2
    spread = [
        1 / (middle + span / 2 * math.cos(math.pi * k / (count - 1))) for k in range(1, count - 1)
    ]
    near = NEAR * span / (count - 1)
    chosen: list[float] = []
    for um in [shortest, longest, *always]:
        if shortest <= um <= longest and all(abs(um - other) > 1e-6 for other in chosen):
            chosen.append(um)
    for um in spread:
        if all(abs(1 / um - 1 / other) > near for other in chosen):
            chosen.append(round(um, 6))
    return sorted(chosen)


def wavelength_bands(
    own_um: Sequence[float], asked: Asked, limits_um: tuple[float, float] | None = None
) -> tuple[list[list[float]], str]:
    """The wavelengths to sample (um, ascending), in one list for each run of Zemax, and why.

    Zemax holds 24 wavelengths, so a wide range is split into bands of equal width in
    1 / wavelength; neighbouring bands share the wavelength where they join. Each has enough
    wavelengths to be interpolated on its own.

    Parameters
    ----------
    own_um : sequence of float
        The file's own wavelengths. They are always sampled.
    asked : Asked
        ``from_nm`` and ``to_nm`` move the ends; ``include_nm`` are sampled as well.
    limits_um : tuple of float, optional
        The range the black box was found to work in: nothing outside it is sampled.
    """
    included = [nm / 1000 for nm in asked.include_nm]
    if limits_um is not None:
        included = [um for um in included if limits_um[0] <= um <= limits_um[1]]
    always = [*own_um, *included]
    ends = [nm / 1000 for nm in (asked.from_nm, asked.to_nm) if nm is not None]
    shortest = min([*always, *([ends[0]] if asked.from_nm is not None else [])])
    longest = max([*always, *([ends[-1]] if asked.to_nm is not None else [])])
    if limits_um is not None:
        shortest, longest = max(shortest, limits_um[0]), min(longest, limits_um[1])

    file_range = f"{1000 * min(own_um):g} to {1000 * max(own_um):g} nm"
    if min(own_um) == max(own_um):
        file_range = f"{1000 * min(own_um):g} nm"
    if longest - shortest < ONE_WAVELENGTH_SPAN_UM:
        chosen = sorted({round(um, 9) for um in [*always, shortest, longest]})
        return [chosen], (
            f"the file is for {file_range}, in effect one wavelength, so only the wavelengths "
            "listed are sampled and the white box can be used at those only. If the lens is used "
            "at others, give --from-nm and --to-nm."
        )

    for count in range(1, MOST_BANDS + 1):
        inverse = np.linspace(1 / shortest, 1 / longest, count + 1)
        edges = [shortest, *(round(1 / float(v), 3) for v in inverse[1:-1]), longest]
        bands = [one_band(low, high, always) for low, high in zip(edges, edges[1:])]
        if max(len(band) for band in bands) <= ZEMAX_MOST_WAVELENGTHS:
            break
    else:
        raise ValueError(
            f"these are too many wavelengths ({sum(len(band) for band in bands)}): give fewer "
            "with --include-nm. The white box can be used at any wavelength in its range."
        )
    asked_for = asked.from_nm is not None or asked.to_nm is not None or bool(asked.include_nm)
    why = (
        f"the file has {file_range}, and you asked for more or other wavelengths"
        if asked_for
        else f"from the file's shortest wavelength to its longest, {file_range}. If you use the "
        "lens outside that, give --from-nm and --to-nm"
    )
    if len(bands) > 1:
        why += (
            f". Zemax holds {ZEMAX_MOST_WAVELENGTHS} wavelengths at once, so this is done in "
            f"{len(bands)} runs that share the wavelength where they meet"
        )
    return bands, why + "."


# ---------------------------------------------------------------- field and beam


def angles_to_try_deg(own_deg: float) -> list[float]:
    """The angles (degrees) at which the lens's own beam is tried, rising from the axis to the
    widest that is considered: three times the file's largest field, within limits."""
    ceiling = FIELD_CEILING_FACTOR * own_deg if own_deg > 0 else FIELD_CEILING_WITHOUT_ONE_DEG
    ceiling = max(own_deg, min(ceiling, FIELD_CEILING_DEG))
    steps = math.floor(ceiling / ANGLE_STEP_DEG + 1e-9)
    angles = [k * ANGLE_STEP_DEG for k in range(steps + 1)]
    return angles if ceiling - angles[-1] < 1e-6 else [*angles, ceiling]


def widest_beam_considered_mm(own_radius_mm: float) -> float:
    """The largest beam radius to sample if the lens passes rays that far out."""
    return max(own_radius_mm + BEAM_MARGIN_MM, BEAM_FACTOR * own_radius_mm)


def coarse_rays(
    own_radius_mm: float, angles_deg: Sequence[float]
) -> tuple[list[tuple[float, ...]], list[tuple[float, ...]]]:
    """Rays ``(x, y, z, l, m, n)`` at the stop that find where the lens stops light.

    Returns the file's own beam at each angle (evenly over its area, the same number at each
    angle), and rays in the plane of the tilt at heights across the widest beam considered.
    """
    ring = own_radius_mm * np.sqrt((np.arange(OWN_BEAM_RINGS) + 0.5) / OWN_BEAM_RINGS)
    turn = 2 * np.pi * (np.arange(OWN_BEAM_ARMS) + 0.5) / OWN_BEAM_ARMS
    disc = [(float(r * np.cos(t)), float(r * np.sin(t))) for r in ring for t in turn]
    widest = widest_beam_considered_mm(own_radius_mm)
    line = [(0.0, float(y)) for y in np.linspace(-widest, widest, 2 * HEIGHTS + 1)]

    def tilted(points: list[tuple[float, float]]) -> list[tuple[float, ...]]:
        return [
            (x, y, 0.0, 0.0, math.sin(math.radians(angle)), math.cos(math.radians(angle)))
            for angle in angles_deg
            for x, y in points
        ]

    return tilted(disc), tilted(line)


def passing_shares(passed: Sequence[bool], angles_deg: Sequence[float]) -> list[float]:
    """The share of the own beam that passed at each angle (``coarse_rays``' first list)."""
    by_angle = np.asarray(passed, dtype=float).reshape(len(angles_deg), -1)
    return [float(share) for share in by_angle.mean(1)]


def widest_passing_mm(
    passed: Sequence[bool], own_radius_mm: float, angles_deg: Sequence[float], largest_deg: float
) -> float:
    """The largest height (mm) of a ray that passed at an angle up to ``largest_deg``
    (``coarse_rays``' second list); 0 if none did."""
    widest = widest_beam_considered_mm(own_radius_mm)
    heights = np.abs(np.linspace(-widest, widest, 2 * HEIGHTS + 1))
    by_angle = np.asarray(passed, dtype=bool).reshape(len(angles_deg), -1)
    inside = by_angle[np.asarray(angles_deg) <= largest_deg + 1e-9].any(0)
    return float(heights[inside].max()) if inside.any() else 0.0


def choose_field(
    own_deg: float, angles_deg: Sequence[float], shares: Sequence[float], asked: Asked
) -> tuple[float, str]:
    """The largest field angle to sample (degrees), and why.

    Raises
    ------
    ValueError
        If the user asked for less than the file's own largest field (the white box is tested
        there), or the lens passes none of its own beam on the axis.
    """
    if shares[0] < STOPPED_BELOW:
        raise ValueError(
            f"only {100 * shares[0]:.0f} % of the file's own beam gets through the box on the "
            "axis, so nothing can be sampled. Check in OpticStudio that the maker's file traces."
        )
    if asked.field_deg is not None:
        if asked.field_deg < own_deg - 1e-9:
            raise ValueError(
                f"--field-deg {asked.field_deg:g} is less than the file's own largest field, "
                f"{own_deg:.4g} deg, where the white box is tested: give at least that."
            )
        return asked.field_deg, "you asked for it."
    for angle, share in zip(angles_deg, shares, strict=True):
        if share < STOPPED_BELOW:
            found = f"the lens passes {100 * share:.0f} % of its own beam at {angle:g} deg"
            if angle < own_deg:
                return own_deg, f"{found}, but the file itself has a field at {own_deg:.4g} deg."
            return angle, f"{found}, so all but the last of the fall-off is inside."
    return angles_deg[-1], (
        f"the lens still passes {100 * shares[-1]:.0f} % of its own beam there; the search ends "
        "at this angle"
        + (
            f" ({FIELD_CEILING_FACTOR:g} times the file's largest field"
            f", at most {FIELD_CEILING_DEG:g} deg)."
            if own_deg > 0
            else " for a file with no field off the axis."
        )
        + " If you use the lens further out, give --field-deg."
    )


def fields_to_test_deg(
    file_angles_deg: Sequence[float],
    largest_deg: float,
    angles_deg: Sequence[float],
    shares: Sequence[float],
) -> list[float]:
    """The angles (degrees, ascending) that stand for the file's own fields: its own (at most
    four, with the axis and the largest), or for a file with none off the axis, up to where
    all of the beam passes."""
    own = sorted({round(abs(angle), 9) for angle in file_angles_deg} | {0.0})
    if own[-1] == 0.0:
        whole = [a for a, share in zip(angles_deg, shares, strict=True) if share >= WHOLE_BEAM]
        reach = min(max(whole, default=0.0) or largest_deg, largest_deg / USUAL_FIELD_FACTOR)
        return [0.0, 0.7 * reach, reach]
    if len(own) > 4:
        own = [own[round(k * (len(own) - 1) / 3)] for k in range(4)]
    return own


def choose_beam(own_radius_mm: float, widest_ray_mm: float, asked: Asked) -> tuple[float, str]:
    """The beam radius to sample (mm), and why.

    Raises
    ------
    ValueError
        If the user asked for less than the file's own beam.
    """
    own = f"the file's own beam is {2 * own_radius_mm:.4g} mm wide"
    if asked.beam_mm is not None:
        if asked.beam_mm / 2 < own_radius_mm - 1e-6:
            raise ValueError(
                f"--beam-mm {asked.beam_mm:g} is less than the file's own beam, "
                f"{2 * own_radius_mm:.4g} mm, where the white box is tested: give at least that."
            )
        return max(asked.beam_mm / 2, own_radius_mm), f"you asked for it; {own}."
    considered = widest_beam_considered_mm(own_radius_mm)
    useful = math.ceil(BEYOND_WIDEST_RAY * widest_ray_mm / RADIUS_STEP_MM - 1e-9) * RADIUS_STEP_MM
    if useful < considered:
        return max(useful, own_radius_mm), (
            f"{own}, and the lens passes no ray further than about {widest_ray_mm:.3g} mm from "
            "the axis."
        )
    return considered, (
        f"{own}; the rest is for a beam that walks off the centre or has wide wings. If yours is "
        "wider, give --beam-mm."
    )


def ray_counts(
    own_radius_mm: float, own_deg: float, radius_mm: float, largest_deg: float
) -> tuple[int, int, str]:
    """Rays per wavelength for the fit and for the test, and why: about as close together
    whatever the size of the domain, within limits."""
    usual = USUAL_FIELD_FACTOR * own_deg * (own_radius_mm + USUAL_MARGIN_MM)
    factor = (largest_deg * radius_mm / usual) ** 2
    held = min(max(factor, 1.0), MOST_RAYS_FACTOR)
    return (
        round(FIT_RAYS * held),
        round(TEST_RAYS * held),
        f"{held:.2g} times the usual number, for the size of the field and beam.",
    )


def wide_fields_deg(
    own_deg: float, largest_deg: float, angles_deg: Sequence[float], shares: Sequence[float]
) -> list[dict[str, float]]:
    """Fields (degrees, ``x`` and ``y``) beyond the file's own, near the edge of the domain, at
    which Zemax's own rays test the fit: one half way out, the furthest where the middle of the
    beam still gets through, and one off both axes.

    Where the lens stops much of its beam before the file's largest field, only the last.
    """
    through = [
        angle
        for angle, share in zip(angles_deg, shares, strict=True)
        if share >= CHIEF_PASSES and angle <= 0.95 * largest_deg
    ]
    furthest = max(through, default=0.0)
    beyond = furthest > own_deg
    half_way = (own_deg + furthest) / 2 if beyond else furthest
    along_y = [half_way, furthest] if beyond else []
    turn = math.radians(50.0)  # not 45: x and y must not be interchangeable
    tangent = math.tan(math.radians(half_way))
    both = {
        "x": math.degrees(math.atan(tangent * math.cos(turn))),
        "y": math.degrees(math.atan(tangent * math.sin(turn))),
    }
    return [{"x": 0.0, "y": angle} for angle in along_y] + ([both] if half_way > 0 else [])


# ---------------------------------------------------------------- the plan


def make_plan(
    lens: LensFile,
    asked: Asked,
    angles_deg: Sequence[float],
    own_beam_passed: Sequence[bool],
    heights_passed: Sequence[bool],
    limits_um: tuple[float, float] | None = None,
) -> Plan:
    """Choose everything. ``own_beam_passed`` and ``heights_passed`` say which of ``coarse_rays``
    got through, traced at ``angles_deg`` (``angles_to_try_deg``)."""
    asked.check()
    shares = passing_shares(own_beam_passed, angles_deg)
    bands, why_wavelengths = wavelength_bands(lens.wavelengths_um, asked, limits_um)
    largest_deg, why_field = choose_field(lens.largest_field_deg, angles_deg, shares, asked)
    fields = fields_to_test_deg(lens.field_angles_deg, largest_deg, angles_deg, shares)
    widest = widest_passing_mm(heights_passed, lens.beam_radius_mm, angles_deg, largest_deg)
    radius, why_beam = choose_beam(lens.beam_radius_mm, widest, asked)
    fit_rays, test_rays, why_rays = ray_counts(lens.beam_radius_mm, fields[-1], radius, largest_deg)
    return Plan(
        bands_um=bands,
        beam_radius_mm=radius,
        largest_field_deg=largest_deg,
        field_angles_deg=fields,
        wide_fields_deg=wide_fields_deg(fields[-1], largest_deg, angles_deg, shares),
        fit_rays=fit_rays,
        test_rays=test_rays,
        reasons={
            "wavelengths": why_wavelengths,
            "field": why_field,
            "beam": why_beam,
            "rays": why_rays,
        },
        passing=[[float(a), round(share, 4)] for a, share in zip(angles_deg, shares, strict=True)],
    )


def describe(lens: LensFile, plan: Plan, found: Sequence[str] = ()) -> str:
    """The plan in plain words, for the screen. ``found`` are more lines on the file."""
    waves = plan.bands_um
    file_waves = ", ".join(f"{1000 * um:g}" for um in lens.wavelengths_um)
    file_fields = ", ".join(f"{angle:.4g}" for angle in lens.field_angles_deg)
    count = sum(len(band) for band in waves)
    minutes = max(1, math.ceil(plan.seconds / 60))
    lines = [
        "Found in the maker's file:",
        f"  wavelengths: {file_waves} nm",
        f"  beam: {2 * lens.beam_radius_mm:.4g} mm wide",
        f"  fields: {file_fields} deg from the axis",
        *(f"  {line}" for line in found),
        "Plan:",
        f"  wavelengths: {1000 * waves[0][0]:g} to {1000 * waves[-1][-1]:g} nm, {count} of them: "
        + plan.reasons["wavelengths"],
        *(
            f"    run {name}: {', '.join(f'{1000 * um:g}' for um in band)}"
            for name, band in zip(plan.band_names, waves, strict=True)
        ),
        f"  field: to {plan.largest_field_deg:.4g} deg from the axis: {plan.reasons['field']}",
        f"  beam: {2 * plan.beam_radius_mm:.4g} mm wide: {plan.reasons['beam']}",
        f"  rays: {plan.fit_rays} to fit and {plan.test_rays} to test, at each wavelength: "
        + plan.reasons["rays"],
        "  also tested at (x, y) = "
        + ", ".join(f"({f['x']:.4g}, {f['y']:.4g})" for f in plan.wide_fields_deg)
        + " deg",
        f"  time: about {minutes} minute{'s' if minutes > 1 else ''}",
    ]
    return "\n".join(lines)
