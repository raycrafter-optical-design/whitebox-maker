"""What is chosen to be sampled, for lenses that are known only by what their files say.

Seven of the stand-ins have the fields, wavelengths and beam of real scan and tube lenses and of an
objective, and a rim where rays sampled from the real lens say that its beam is cut. ``wanted`` is
what those lenses were once sampled with, set by hand.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from stand_in import StandIn

from whitebox_maker import sampling_plan as planning
from whitebox_maker.sample_blackbox import plan_lens
from whitebox_maker.sampling_plan import Asked, LensFile, make_plan, wavelength_bands
from whitebox_maker.surrogate_file import INTERPOLATION_FEWEST

# name: (stand-in's arguments, asked, wanted: (from nm, to nm, field deg, beam radius mm))
LENSES = {
    "50 mm scan lens, 5 wavelengths": (
        dict(wavelengths_nm=[680, 800, 1000, 1300, 1600], fields=[0, 5, 9, 11.5], beam_mm=4,
             rim=(47, 12.07)),
        Asked(),
        (680, 1600, 16.2, 6),  # 16.2 deg: the corner of a galvo pair at 11.5 deg
    ),
    "200 mm tube lens, image heights": (
        dict(wavelengths_nm=[680, 800, 1000, 1300, 1600], fields=[0, 6, 10, 11], beam_mm=20,
             rim=(189, 26), focal_length_mm=199.5),
        Asked(),
        (680, 1600, 5, 16),
    ),
    # The rays sampled at 15.6 deg: none of 619 got through at 750 nm, so 15.5 will do for 16
    "54 mm scan lens, 4 mm beam": (
        dict(wavelengths_nm=[810, 850, 890], fields=[0, 7.5, 10.6], beam_mm=4, rim=(56, 13.75)),
        Asked(from_nm=750, to_nm=1380),
        (750, 1380, 15.5, 5),
    ),
    "54 mm scan lens, 850 nm": (
        dict(wavelengths_nm=[750, 850, 950], fields=[0, 10.253, 14.5], beam_mm=6,
             rim=(41, 15.45)),
        Asked(to_nm=1070),
        (750, 1070, 21, 6),
    ),
    "54 mm scan lens, 1050 nm": (
        dict(wavelengths_nm=[950, 1050, 1150], fields=[0, 10.253, 14.5], beam_mm=6,
             rim=(38.4, 14.7)),
        Asked(from_nm=750, to_nm=1200),
        (750, 1200, 24, 6),
    ),
    "objective, stop as wide as the glass": (
        dict(wavelengths_nm=[910, 920, 930], fields=[0, 1.732, 2.449, 3, -3], beam_mm=20,
             rim=(1, 10.5), aperture_type="FloatByStopSize", works_nm=(405, 1300),
             behind=[(0.17, "BK7"), (0.35, "WATER")]),
        Asked(from_nm=400, to_nm=1300),
        (405, 1300, 8.5, 13),
    ),
    "laser scan lens with mirrors": (
        dict(wavelengths_nm=[1062, 1064, 1066], fields=[0], beam_mm=12, rim=(66, 28.5),
             aperture_type="FloatByStopSize", mirror_angles_deg=[0, 10.03, 20.05, 28.67, 14.3]),
        Asked(),
        (1062, 1066, 24, 9),
    ),
}  # fmt: skip


@pytest.mark.parametrize("name", LENSES)
def test_the_choices_cover_what_was_once_set_by_hand(name):
    arguments, asked, (from_nm, to_nm, field_deg, radius_mm) = LENSES[name]
    lens = StandIn(**arguments)

    plan, text = plan_lens(lens, asked)

    waves = [um for band in plan.bands_um for um in band]
    assert waves[0] == pytest.approx(from_nm / 1000) and waves[-1] == pytest.approx(to_nm / 1000)
    assert {nm / 1000 for nm in arguments["wavelengths_nm"]} <= set(waves)
    assert plan.largest_field_deg >= field_deg and plan.beam_radius_mm >= radius_mm
    # Not without end either: twice as far as was thought enough at the most
    assert plan.largest_field_deg <= 2 * field_deg and plan.beam_radius_mm <= 1.3 * radius_mm
    own = max(plan.field_angles_deg)
    assert plan.field_angles_deg[0] == 0.0 and own <= plan.largest_field_deg
    skew = plan.wide_fields_deg[-1]
    assert skew["x"] > 0 and skew["y"] > 0 and skew["x"] != pytest.approx(skew["y"], abs=0.1)
    for words in ("Found in the maker's file", "wavelengths", "field: to", "beam", "minute"):
        assert words in text


def test_the_wide_test_fields_lie_beyond_the_files_and_where_the_beams_middle_passes():
    arguments, asked, _wanted = LENSES["50 mm scan lens, 5 wavelengths"]
    lens = StandIn(**arguments)
    plan, _text = plan_lens(lens, asked)
    distance_mm, radius_mm = arguments["rim"]
    assert len(plan.wide_fields_deg) == 3
    for wide in plan.wide_fields_deg:
        tangent = math.hypot(*(math.tan(math.radians(wide[axis])) for axis in "xy"))
        assert 11.5 < math.degrees(math.atan(tangent)) < plan.largest_field_deg
        assert distance_mm * tangent < radius_mm


def test_a_lens_nobody_has_heard_of_goes_through_the_plan():
    """An eighth lens: a visible tube lens, its beam given by an f-number."""
    lens = StandIn(
        [480, 546, 644], [0, 1.5, 3.1], 18.0, rim=(100, 17.0), aperture_type="ImageSpaceFNum"
    )
    plan, text = plan_lens(lens, Asked())

    assert len(plan.bands_um) == 1 and len(plan.bands_um[0]) >= INTERPOLATION_FEWEST
    assert {0.480, 0.546, 0.644} <= set(plan.bands_um[0])
    assert plan.beam_radius_mm == pytest.approx(14.4)
    # at 9.3 deg, three times the file's 3.1, the middle of the beam is 16.4 mm out
    assert plan.largest_field_deg == pytest.approx(9.3) and "--field-deg" in plan.reasons["field"]
    assert "480 to 644 nm" in text and "18 mm wide" in text


def test_a_file_with_only_an_on_axis_field_is_tested_as_far_as_its_whole_beam_passes():
    lens = StandIn([500, 600], [0], 10.0, rim=(50, 12.0))
    plan, _text = plan_lens(lens, Asked())
    # the beam's edge is 5 mm + 50 mm tan(angle): cut from 8 deg, all but gone at 18
    assert max(plan.field_angles_deg) == pytest.approx(7.5, abs=0.6)
    assert plan.largest_field_deg == pytest.approx(18, abs=1)


# ---------------------------------------------- wavelengths


def test_the_files_own_range_is_not_left_unless_asked():
    (band,), why = wavelength_bands([0.75, 0.85, 0.95], Asked())
    assert (band[0], band[-1]) == (0.75, 0.95) and "--from-nm" in why
    (band,), _why = wavelength_bands([0.75, 0.85, 0.95], Asked(to_nm=1070))
    assert (band[0], band[-1]) == (0.75, 1.07)
    # the file's own are always in, also when the range asked for has none of them
    (band,), _why = wavelength_bands([0.92], Asked(from_nm=700, to_nm=800))
    assert band[-1] == 0.92


def test_wavelengths_asked_for_are_sampled_exactly():
    bands, _why = wavelength_bands([0.75, 0.95], Asked(include_nm=(780, 1064)))
    assert {0.78, 1.064} <= set(bands[0]) and bands[0][-1] == 1.064


def test_a_laser_lens_stays_at_its_own_wavelengths():
    bands, why = wavelength_bands([1.062, 1.064, 1.066], Asked())
    assert bands == [[1.062, 1.064, 1.066]] and "one wavelength" in why
    assert wavelength_bands([1.064], Asked())[0] == [[1.064]]


@pytest.mark.parametrize("ends_nm", [(400, 1300), (400, 1000), (350, 2500), (910, 930)])
def test_a_wide_range_is_split_into_runs_that_zemax_can_hold_and_that_meet(ends_nm):
    bands, _why = wavelength_bands([0.91, 0.92, 0.93], Asked(*ends_nm))
    assert all(INTERPOLATION_FEWEST <= len(band) <= 24 for band in bands)
    assert all(band == sorted(set(band)) for band in bands)
    assert [band[-1] for band in bands[:-1]] == [band[0] for band in bands[1:]]
    assert (len(bands) > 1) == (ends_nm != (910, 930))


def test_points_lie_closer_together_in_the_blue():
    (band,), _why = wavelength_bands([0.45, 1.0], Asked())
    steps = np.diff(band)
    middle = len(steps) // 2
    assert steps[: middle // 2 + 1].max() < steps[-middle // 2 :].max()


def test_too_many_wavelengths_asked_for_are_refused():
    many = tuple(700 + 0.5 * k for k in range(200))
    with pytest.raises(ValueError, match="--include-nm"):
        wavelength_bands([0.70, 0.80], Asked(include_nm=many))


# ---------------------------------------------- field, beam and rays


def test_the_field_ends_where_the_lens_stops_its_own_beam_and_says_so():
    angles = [0.0, 5.0, 10.0, 15.0, 20.0]
    largest, why = planning.choose_field(10.0, angles, [1, 1, 1, 0.4, 0.01], Asked())
    assert largest == 20.0 and "1 % of its own beam at 20 deg" in why
    largest, why = planning.choose_field(10.0, angles, [1, 1, 1, 1, 0.9], Asked())
    assert largest == 20.0 and "still passes 90 %" in why and "--field-deg" in why
    largest, why = planning.choose_field(18.0, angles, [1, 1, 1, 0.01, 0], Asked())
    assert largest == 18.0 and "the file itself has a field" in why


def test_less_than_the_files_own_field_or_beam_is_refused():
    with pytest.raises(ValueError, match="less than the file's own largest field"):
        planning.choose_field(10.0, [0.0], [1.0], Asked(field_deg=5))
    with pytest.raises(ValueError, match="less than the file's own beam"):
        planning.choose_beam(5.0, 9.0, Asked(beam_mm=8))
    assert planning.choose_beam(5.0, 9.0, Asked(beam_mm=30))[0] == 15.0


def test_a_box_that_passes_nothing_is_reported():
    with pytest.raises(ValueError, match="nothing can be sampled"):
        planning.choose_field(10.0, [0.0, 5.0], [0.0, 0.0], Asked())


def test_the_beam_goes_a_quarter_beyond_the_widest_ray_that_passes():
    assert planning.choose_beam(10.0, 10.4, Asked())[0] == 13.0
    assert planning.choose_beam(10.0, 15.9, Asked())[0] == 16.0
    assert planning.choose_beam(2.0, 5.9, Asked())[0] == 6.0


def test_a_wider_domain_has_more_rays_within_limits():
    usual = planning.ray_counts(2.0, 10.0, 5.0, 12.0)[:2]
    assert usual == (25_000, 5_000)
    assert planning.ray_counts(2.0, 10.0, 6.0, 12.0)[0] == round(25_000 * 1.2**2)
    assert planning.ray_counts(2.0, 10.0, 20.0, 45.0)[0] == 62_500


@pytest.mark.parametrize(
    "asked",
    [
        Asked(from_nm=0.92),  # micrometres
        Asked(from_nm=1300, to_nm=800),
        Asked(include_nm=(1.064,)),
        Asked(field_deg=-3),
        Asked(field_deg=95),
        Asked(beam_mm=0),
    ],
)
def test_numbers_that_cannot_be_meant_are_refused(asked):
    with pytest.raises(ValueError, match="--"):
        asked.check()


def test_the_plan_needs_nothing_but_numbers():
    lens = LensFile((0.8, 1.0), 2.0, (0.0, 10.0))
    angles = planning.angles_to_try_deg(10.0)
    disc, line = planning.coarse_rays(2.0, angles)
    plan = make_plan(lens, Asked(), angles, [True] * len(disc), [True] * len(line))
    assert plan.largest_field_deg == 30.0 and plan.beam_radius_mm == 6.0
    assert plan.as_dict()["about_seconds"] > 60
