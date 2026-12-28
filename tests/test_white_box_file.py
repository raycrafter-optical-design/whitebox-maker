"""The finished white box file: what is written is read back, and what is wrong is named."""

import json
import subprocess
import sys

import numpy as np
import pytest
from made_up import FOCAL_MM, FRONT_MM, housing, surrogate, write_fit

from whitebox_maker import surrogate_file
from whitebox_maker.white_box_file import (
    MakerFile,
    Transmission,
    WhiteBox,
    WhiteBoxError,
    as_dict,
    file_name,
    read_white_box,
    white_box_from_dict,
    write_white_box,
)


@pytest.fixture(scope="module")
def fit(tmp_path_factory):
    path = write_fit(tmp_path_factory.mktemp("fit") / "fit.json")
    return json.loads(path.read_text(encoding="utf-8"))


def least(fit) -> dict:
    """The least that a file must hold."""
    return {
        "format": "raycrafter-whitebox",
        "version": "1.0",
        "maker": "Acme",
        "part_number": "SL-50",
        "kind": "scan lens",
        "fit": fit,
    }


def test_everything_written_is_read_back(tmp_path, fit):
    box = WhiteBox(
        maker="Acme Öptics",
        part_number="SL-50",
        kind="microscope objective",
        fit=fit,
        listed_name="SL-50 (black box)",
        notes='Has a "collar".',
        input_stop_radius_mm=4.0,
        maker_field_deg=10.0,
        numerical_aperture=0.1,
        cover_glass_mm=0.0,
        water_behind_cover_glass_mm=0.35,
        transmission=Transmission((800.0, 1100.0), (0.8, 0.9), "a paper"),
        same_optics_as=("Acme SL-51",),
        coated_for_nm=850.0,
        drawn_radius_mm=15.0,
        housing=housing(),
        housing_ends_behind_mm=-0.5,
        maker_files=(MakerFile("made_up.zar", "ab" * 32),),
        made_with="whitebox-maker 1",
        made_on="2026-01-02",
        verdict="pass",
    )
    path = tmp_path / file_name(box.maker, box.part_number)
    write_white_box(box, path)

    assert path.name == "Acme-Öptics_SL-50.raycrafter-whitebox"
    assert read_white_box(path) == box
    assert [each.name for each in tmp_path.iterdir()] == [path.name]


def test_rays_through_the_file_are_those_of_the_fit(tmp_path, fit):
    write_white_box(white_box_from_dict(least(fit)), tmp_path / "a")
    rays = np.random.default_rng(2).uniform(-1, 1, (500, 4)) * [4, 4, 0.18, 0.18]
    before, after = surrogate_file.from_dict(fit), read_white_box(tmp_path / "a").fit
    for um in (0.8, 0.9137):
        for old, new in zip(
            before.trace(rays, um), surrogate_file.from_dict(after).trace(rays, um)
        ):
            np.testing.assert_array_equal(old, new)


def test_what_is_missing_is_worked_out(fit):
    box = white_box_from_dict(least(fit))

    assert (box.input_side, box.output_side, box.focus_side) == ("scan mirror", "focus", "output")
    assert box.name_in_lists == "Acme SL-50"
    assert box.focal_length_mm == pytest.approx(FOCAL_MM, rel=1e-3)
    assert box.scan_mirror_in_front_mm == FRONT_MM
    assert box.wavelength_ranges_nm == [pytest.approx((800.0, 1100.0))]
    assert "Acme SL-50 as a black box" in box.text_about and "800-1100 nm" in box.text_about
    assert box.worst_error("image_max_mm") == 2e-6
    assert box.housing is None and box.numerical_aperture is None


def test_a_lens_that_spreads_light_or_leaves_it_parallel_has_no_focus(tmp_path):
    for focal_mm in (-50.0, 1e9):
        fit = json.loads(write_fit(tmp_path / "f.json", focal_mm=focal_mm).read_text())
        assert white_box_from_dict(least(fit)).focus_side == "none"


def test_a_few_wavelengths_are_each_on_their_own(tmp_path):
    fit = json.loads(write_fit(tmp_path / "f.json", wavelengths=3).read_text())
    assert white_box_from_dict(least(fit)).wavelength_ranges_nm == [
        (800.0, 800.0),
        (950.0, 950.0),
        (1100.0, 1100.0),
    ]


def test_a_newer_minor_version_and_unknown_fields_are_passed_over(fit):
    content = least(fit) | {"version": "1.7", "smell": "roses", "housing": housing().as_dict()}
    content["housing"]["sections"][0]["shine"] = 3
    assert white_box_from_dict(content).housing == housing()


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"format": "something"}, "not a white box"),
        ({"format": "blackbox-ray-transfer"}, "whitebox-maker build"),
        ({"version": "2.0"}, "Get a newer version"),
        ({"version": 1}, "it must be text like"),
        ({"maker": ""}, '"maker" is missing'),
        ({"kind": "telescope"}, "must be one of microscope objective"),
        ({"numerical_aperture": "0.5"}, '"numerical_aperture" is'),
        ({"drawn_radius_mm": 0}, "more than 0"),
        ({"input_stop_radius_mm": True}, "must be a number"),
        ({"sides": {"focus": "left"}}, '"focus" in "sides"'),
        ({"transmission": {"wavelengths_nm": [800], "values": [86]}}, "from 0 to 1"),
        ({"transmission": {"wavelengths_nm": [900, 800], "values": [1, 1]}}, "short to long"),
        ({"housing": {"sections": []}}, "the housing is wrong"),
        ({"fit": None}, '"fit" is missing'),
        ({"made_from": {"verdict": "maybe"}}, '"verdict"'),
    ],
)
def test_what_is_wrong_is_named(fit, change, said):
    with pytest.raises(WhiteBoxError, match=said):
        white_box_from_dict(least(fit) | change)


@pytest.mark.parametrize(
    ("damage", "said"),
    [
        (lambda fit: fit["wavelengths"][2]["transfer"]["position"].pop(), "position"),
        (lambda fit: fit["wavelengths"][2]["transfer"].update(order=10**9), "transfer"),
        (lambda fit: fit["wavelengths"].reverse(), "not in order"),
        (lambda fit: fit["wavelengths"].clear(), "no wavelengths"),
        (lambda fit: fit["domain"].update(sine=2), "domain"),
        (lambda fit: fit["geometry"].pop("image_z_mm"), "geometry"),
        (lambda fit: fit.update(version=3), "version 3"),
        (lambda fit: fit.update(version=2), "wavelength bands"),
        (lambda fit: fit.update(version=2, interpolation={"bands": [{"um": [1, 0.9]}]}), "bands"),
    ],
)
def test_a_damaged_fit_is_refused(fit, damage, said):
    copy = json.loads(json.dumps(fit))
    damage(copy)
    with pytest.raises(WhiteBoxError, match=said):
        white_box_from_dict(least(copy))


def test_files_that_are_not_white_boxes_are_named(tmp_path):
    with pytest.raises(WhiteBoxError, match="There is no file"):
        read_white_box(tmp_path / "none")
    for content, said in ((b"\xff\xfe\x00", "as text"), (b"{", "damaged"), (b"[NaN]", "NaN")):
        (tmp_path / "bad").write_bytes(content)
        with pytest.raises(WhiteBoxError, match=said):
            read_white_box(tmp_path / "bad")


@pytest.mark.parametrize("note", ["see C:\\lenses\\a.zar", "from /Users/someone/a.zar"])
def test_a_path_of_the_users_computer_is_not_written(tmp_path, fit, note):
    with pytest.raises(WhiteBoxError, match="path of a file"):
        write_white_box(white_box_from_dict(least(fit) | {"notes": note}), tmp_path / "a")
    assert not list(tmp_path.iterdir())


def test_the_fit_in_the_file_is_the_fit_as_it_was(fit):
    assert as_dict(white_box_from_dict(least(fit)))["fit"] == fit


def test_the_reader_needs_numpy_only():
    code = (
        "import sys; before = set(sys.modules); import whitebox_maker.white_box_file; "
        "print({m.split('.')[0] for m in set(sys.modules) - before} - set(sys.stdlib_module_names))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert eval(done.stdout) <= {"numpy", "whitebox_maker"}


def test_the_made_up_lens_is_as_said():
    assert surrogate().paraxial(0.95)["back_focal_point_z_mm"] == pytest.approx(100.0, abs=1e-6)
