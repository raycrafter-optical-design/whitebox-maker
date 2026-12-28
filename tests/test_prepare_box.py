"""The preparation of a black-box file for sampling, with a stand-in for Zemax."""

import math
from types import SimpleNamespace

import pytest
from stand_in import Row, StandIn

from whitebox_maker import prepare_box


def test_a_file_with_its_stop_on_surface_one_is_left_alone():
    lens = StandIn([800], [0, 10], 4.0, rim=(20, 10))
    assert prepare_box.unfold_before_box(lens) is None
    assert len(lens.rows) == 5


def test_mirrors_are_taken_out_and_their_angles_become_the_fields():
    lens = StandIn([1064], [0], 12.0, rim=(60, 30), mirror_angles_deg=[10, 0, 20, 10])

    prepared = prepare_box.prepare(lens)

    done = prepared["unfolded_before_box"]
    assert done["surfaces_removed"] == 4  # a dummy in front of the stop, and the mirror's three
    assert done["stop_to_box_mm"] == pytest.approx(25.0)  # 5 and, folded back, 20
    assert lens.rows[1].Thickness == pytest.approx(25.0) and lens.rows[1].IsStop
    assert prepared["field_angles_deg"] == pytest.approx([0, 10, 20])
    assert [field.Y for field in lens.fields.members] == pytest.approx([0, 10, 20])
    assert prepared["box_surface"] == 2 and lens.NumberOfConfigurations == 1


def test_mirrors_behind_a_stop_on_surface_one_are_taken_out_too():
    lens = StandIn([1064], [0], 12.0, rim=(60, 30), mirror_angles_deg=[0, 15])
    del lens.rows[1]  # the dummy
    assert lens.rows[1].IsStop
    assert prepare_box.prepare(lens)["field_angles_deg"] == pytest.approx([0, 15])


def test_mirrors_that_are_never_at_rest_stop_the_sampling():
    lens = StandIn([1064], [0], 12.0, rim=(60, 30), mirror_angles_deg=[10, 20])
    with pytest.raises(RuntimeError, match="no configuration with the mirrors at rest"):
        prepare_box.prepare(lens)


def test_unfolding_that_changes_the_rays_stops_the_sampling(monkeypatch):
    lens = StandIn([1064], [0, 5], 12.0, rim=(60, 30), mirror_angles_deg=[0, 10])
    outputs = iter([[(1.0, 0.0)], [(1.1, 0.0)]])
    monkeypatch.setattr(prepare_box, "radial_output", lambda *_: next(outputs))
    with pytest.raises(RuntimeError, match="unfolding changed the rays"):
        prepare_box.unfold_before_box(lens)


def test_image_height_fields_become_the_chief_rays_angles():
    lens = StandIn([800], [0, 6, 11], 20.0, rim=(189, 26), focal_length_mm=200.0)

    prepared = prepare_box.prepare(lens)

    wanted = [math.degrees(math.atan(height / 200)) for height in (0, 6, 11)]
    assert prepared["field_angles_deg"] == pytest.approx(wanted)
    assert [field.Y for field in lens.fields.members] == pytest.approx(wanted)
    assert lens.field_kind == "Angle"
    assert prepared["settings_as_authored"]["field_type"] == "RealImageHeight"


def test_fields_off_both_axes_are_put_on_one_at_the_same_angle_to_the_axis():
    lens = StandIn([800], [0, 3], 4.0, rim=(20, 10))
    lens.fields.members[1].X = 4.0
    (_, angle) = prepare_box.prepare(lens)["field_angles_deg"]
    assert angle == pytest.approx(5.0, abs=0.02)
    assert (lens.fields.members[1].X, lens.fields.members[1].Y) == (0.0, pytest.approx(angle))


def test_a_beam_given_by_an_f_number_becomes_a_diameter():
    lens = StandIn([800], [0, 3], 4.0, rim=(20, 10), aperture_type="ImageSpaceFNum")
    assert prepare_box.prepare(lens)["own_pupil_radius_mm"] == pytest.approx(2.0)
    assert lens.aperture.ApertureType == "EntrancePupilDiameter"


def test_vignetting_factors_and_rectangular_fields_are_undone():
    lens = StandIn([800], [0, 3], 4.0, rim=(20, 10))
    lens.fields.members[1].VCY = 0.2
    lens.fields.Normalization = "Rectangular"
    kinds = SimpleNamespace(Radial="Radial")
    lens.zos.ZOSAPI.SystemData.FieldNormalizationType = kinds
    prepare_box.prepare(lens)
    assert lens.fields.members[1].VCY == 0.0 and lens.fields.Normalization == "Radial"


def test_a_plan_can_have_other_fields_than_the_file():
    lens = StandIn([800], [0, 3, -3], 4.0, rim=(20, 10))
    prepared = prepare_box.prepare(lens, [0.0, 7.0])
    assert [field.Y for field in lens.fields.members] == [0.0, 7.0, 7.0]
    assert prepared["field_angles_deg"] == [0.0, 3.0]


def test_files_that_cannot_be_sampled_say_what_to_do():
    from_the_focus = StandIn([800], [0, 3], 4.0, rim=(20, 10), object_mm=42.0)
    with pytest.raises(ValueError, match="second file of the same lens"):
        prepare_box.prepare(from_the_focus)

    stop_behind = StandIn([800], [0, 3], 4.0, rim=(20, 10))
    stop_behind.rows.insert(3, stop_behind.rows.pop(1))
    with pytest.raises(ValueError, match="is behind the black box"):
        prepare_box.prepare(stop_behind)

    immersion = StandIn([800], [0, 3], 4.0, rim=(20, 10))
    immersion.rows[3] = Row("Standard", 2.0, "WATER")
    with pytest.raises(ValueError, match="immersion objective cannot"):
        prepare_box.prepare(immersion)


@pytest.mark.parametrize(
    ("surface", "row"),
    [
        (0, Row("Standard", math.inf, "WATER")),  # light starts in water
        (4, Row("Standard", 0.17, "WATER")),  # behind a gap of 0 mm, set below
    ],
)
def test_liquid_on_either_side_of_the_lens_is_refused(surface, row):
    """Such a lens was once sampled as if it were in air."""
    lens = StandIn([800], [0, 3], 4.0, rim=(20, 10), behind=[(0.17, "BK7")])
    prepare_box.check_layout(prepare_box.read_surfaces(lens))  # a cover glass behind air is fine
    lens.rows[surface] = row
    if surface == 4:
        lens.rows[3].Thickness = 0.0
    with pytest.raises(ValueError, match="WATER, not.* air"):
        prepare_box.prepare(lens)


def test_a_file_without_a_black_box_or_with_two_says_so():
    lens = StandIn([800], [0, 3], 4.0, rim=(20, 10))
    lens.rows.insert(3, Row("Black Box Lens", 5.0))
    with pytest.raises(RuntimeError, match="holds 2 black boxes"):
        prepare_box.prepare(lens)
    lens.rows = [row for row in lens.rows if "Black" not in row.TypeName]
    with pytest.raises(RuntimeError, match="no black box in this file.*RayCrafter can open"):
        prepare_box.prepare(lens)
