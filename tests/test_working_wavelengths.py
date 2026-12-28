"""Black boxes that do not take every wavelength asked for."""

import pytest
from stand_in import StandIn

from whitebox_maker import working_wavelengths as working
from whitebox_maker.sample_blackbox import plan_lens
from whitebox_maker.sampling_plan import Asked

OWN_UM = [0.91, 0.92, 0.93]


def objective(**changes) -> StandIn:
    arguments = dict(works_nm=(405, 1300)) | changes
    return StandIn([910, 920, 930], [0, 3], 20.0, rim=(1, 10.5), **arguments)


def test_a_box_that_takes_everything_is_left_alone():
    lens = objective()
    assert working.working_range(lens, lens.box, [0.5, 1.2], OWN_UM) is None


def test_the_range_is_shortened_at_either_end_to_what_works():
    # with one refused wavelength among those set, the stand-in gives an error at all of them
    lens = objective()
    found = working.working_range(lens, lens.box, [0.40, 0.42, 0.5, 1.2, 1.35, 1.4], OWN_UM)
    assert found["asked_um"] == [0.40, 1.4] and found["refused_um"] == [0.40, 1.35, 1.4]
    assert found["used_um"] == [0.405, 1.3]


def test_the_user_is_told_and_the_plan_keeps_enough_wavelengths():
    plan, text = plan_lens(objective(), Asked(from_nm=390, to_nm=1000))
    assert plan.bands_um[0][0] == 0.405 and all(len(band) >= 12 for band in plan.bands_um)
    assert "works only from 405 to 1000 nm" in text and plan.wavelength_fall_back["refused_um"]


def test_a_box_that_refuses_the_files_own_wavelength_stops_the_sampling():
    lens = objective(works_nm=(950, 1300))
    with pytest.raises(RuntimeError, match="the maker's file has such a wavelength"):
        working.working_range(lens, lens.box, [1.0], OWN_UM)


def test_a_gap_in_what_works_stops_the_sampling(monkeypatch):
    monkeypatch.setattr(working, "refused", lambda probe, box, um: um == 0.7)
    with pytest.raises(RuntimeError, match="700 nm but works at shorter and longer"):
        working.working_range(None, 2, [0.5, 0.7, 1.0], OWN_UM)


def test_glass_behind_the_box_does_not_shorten_the_range():
    """A specimen's water, which lacks wavelengths beyond 1100 nm, is no part of the lens."""
    lens = objective(behind=[(0.17, "BK7"), (0.35, "WATER")])
    plan, text = plan_lens(lens, Asked(to_nm=1300))
    assert plan.bands_um[-1][-1] == 1.3 and plan.remove_glass_behind_box
    assert "it is taken out" in text and not lens.rows[-2].Material

    lens = objective(behind=[(0.17, "BK7"), (0.35, "WATER")])
    plan, _text = plan_lens(lens, Asked())  # within what the water takes: the file is left alone
    assert not plan.remove_glass_behind_box and lens.rows[-2].Material == "WATER"


def test_a_glass_zemax_keeps_is_reported(monkeypatch):
    lens = objective(behind=[(0.17, "BK7")])
    monkeypatch.setattr(working, "glass_behind_box", lambda surfaces, box: [box + 2])
    with pytest.raises(RuntimeError, match="kept the glass"):
        working.remove_glass_behind_box(lens, lens.box)
