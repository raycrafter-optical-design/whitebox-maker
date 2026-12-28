"""Housings typed by hand, and the reduction of a measured outline. No STEP file needed."""

import json

import numpy as np
import pytest

from whitebox_maker import housing as H
from whitebox_maker.housing_step import HousingError, Profile

TYPED = {
    "colour": "silver",
    "sections": [
        {"start_mm": 0, "end_mm": 4, "start_radius_mm": 12.5, "end_radius_mm": 12.5,
         "marking": "knurl"},
        {"start_mm": 4, "end_mm": 30, "start_radius_mm": 17, "end_radius_mm": 15},
    ],
}  # fmt: skip


def measured(radius_of_z, length_mm=30.0, meridians=None):
    """A profile as the STEP reader would give it, from a rule for the radius."""
    step = 0.05
    z = (np.arange(round(length_mm / step)) + 0.5) * step
    radius = radius_of_z(z)
    if meridians is None:
        meridians = np.repeat(radius[:, None], 8, axis=1)
    none = np.zeros(len(z), dtype=int)
    return Profile(z, radius, radius, none, none, meridians, [None], length_mm, None, "mm")


def test_typed_housing_reads_and_writes_back():
    housing = H.from_json(json.dumps(TYPED))
    assert housing.length_mm == 30
    assert housing.widest_diameter_mm == 34
    assert H.from_json(housing.to_json()) == housing
    assert housing.radius_at([2, 17, 31]).tolist() == [12.5, 16, 0]


def test_reversed_turns_end_for_end():
    housing = H.from_json(json.dumps(TYPED))
    turned = housing.reversed()
    assert turned.sections[0] == H.Section(0, 26, 15, 17)
    assert turned.sections[1].marking == "knurl"
    assert turned.reversed() == housing


@pytest.mark.parametrize(
    "change, message",
    [
        ({"start_mm": 5}, "Section 2 starts at 5 mm but the one before it ends at 4 mm"),
        ({"end_mm": 3}, "not after where it starts"),
        ({"end_radius_mm": 0}, "radii must be more than 0"),
        ({"end_radius_mm": "15"}, "needs a number for end_radius_mm"),
        ({"marking": "thread"}, "marking must be"),
        ({"radius": 3}, "has radius, which is not known"),
    ],
)
def test_mistakes_are_named_in_plain_words(change, message):
    typed = json.loads(json.dumps(TYPED))
    typed["sections"][1].update(change)
    with pytest.raises(HousingError, match=message):
        H.from_json(json.dumps(typed))


def test_a_missing_comma_says_where():
    with pytest.raises(HousingError, match="line 1"):
        H.from_json('{"sections": [] "colour": null}')


def test_small_steps_vanish_and_chamfers_and_grooves_stay():
    def radius(z):
        r = np.full_like(z, 20.0)
        r[z > 8] = 20.1  # a step nobody would see
        r[(z > 12) & (z < 12.3)] = 18.0  # a slit nobody would see
        r[(z > 18) & (z < 19)] = 19.0  # a groove
        return np.minimum(r, 20.1 - np.clip(z - 29, 0, None))  # a chamfer at the end

    sections = H.simplify(measured(radius)).sections
    assert [(round(s.start_mm), round(s.end_mm)) for s in sections] == [
        (0, 18), (18, 19), (19, 29), (29, 30),
    ]  # fmt: skip
    assert sections[1].start_radius_mm == 19.0
    assert sections[-1].end_radius_mm == pytest.approx(19.1, abs=0.05)


def test_a_helical_thread_is_marked_and_given_its_outer_radius():
    step, pitch = 0.05, 0.75
    z = (np.arange(600) + 0.5) * step
    starts = np.arange(8) / 8 * pitch  # followed along 8 directions, the grooves move along
    meridians = np.stack(
        [np.where(z < 6, 12.5 - 0.4 * (((z + shift) % pitch) < 0.35), 15.0) for shift in starts],
        axis=1,
    )
    housing = H.simplify(measured(lambda z: np.where(z < 6, 12.45, 15.0), meridians=meridians))
    assert [s.marking for s in housing.sections] == ["knurl", ""]
    assert housing.sections[0].end_mm == pytest.approx(6, abs=0.8)
    assert housing.sections[0].start_radius_mm == pytest.approx(12.45, abs=0.05)


def test_main_checks_a_typed_file_and_turns_it(tmp_path, capsys):
    typed = tmp_path / "mine.json"
    typed.write_text(json.dumps(TYPED))
    out, picture = tmp_path / "out.json", tmp_path / "out.png"
    assert H.main([str(typed), "--reversed", "--output", str(out), "--preview", str(picture)]) == 0
    assert H.from_json(out.read_text()).sections[0].end_mm == 26
    assert "The outline is good." in capsys.readouterr().out


def test_main_refuses_a_file_that_is_not_step(tmp_path, capsys):
    other = tmp_path / "lens.step"
    other.write_text("solid cube\n")
    assert H.main([str(other)]) == 1
    assert "not a STEP file" in capsys.readouterr().err
