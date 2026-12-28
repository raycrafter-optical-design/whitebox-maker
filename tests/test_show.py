"""The picture of a finished white box."""

import json

import pytest
from made_up import housing, write_fit

from whitebox_maker import cli, show
from whitebox_maker.white_box_file import WhiteBox, write_white_box


@pytest.mark.parametrize(
    "case",
    [
        {"housing": housing(36.0), "maker_field_deg": 10.0, "notes": "A long note. " * 40},
        {"kind": "microscope objective", "input_stop_radius_mm": 4.0, "listed_name": "Long " * 20},
        {"kind": "tube lens", "wavelengths": 6, "verdict": "fail"},
        {"kind": "other", "focal_mm": -50.0},
        {"kind": "other", "focal_mm": 2000.0},
    ],
)
def test_every_kind_of_lens_is_drawn_with_all_words_inside_the_page(
    tmp_path, capsys, monkeypatch, case
):
    from matplotlib.figure import Figure

    outside = []
    save = Figure.savefig

    def checked(figure, *arguments, **options):
        figure.canvas.draw()
        page = figure.bbox
        texts = [*figure.texts, *(text for axes in figure.axes for text in axes.texts)]
        for text in texts:
            box = text.get_window_extent()
            if box.x0 < page.x0 or box.x1 > page.x1 or box.y0 < page.y0 or box.y1 > page.y1:
                outside.append(text.get_text())
        save(figure, *arguments, **options)

    monkeypatch.setattr(Figure, "savefig", checked)
    options = {key: case.pop(key) for key in ("wavelengths", "focal_mm") if key in case}
    fit = json.loads(write_fit(tmp_path / "f.json", **options).read_text())
    box = WhiteBox(
        **({"maker": "Acme", "part_number": "SL-50", "kind": "scan lens"} | case), fit=fit
    )
    write_white_box(box, tmp_path / "a.raycrafter-whitebox")

    picture = tmp_path / "a.png"
    command = ["show", str(tmp_path / "a.raycrafter-whitebox"), "--output", str(picture)]
    assert cli.main(command) == 0
    assert "is good" in capsys.readouterr().out and picture.stat().st_size > 10_000
    assert outside == []


def test_a_plain_body_is_wide_enough_for_the_light_that_comes_out(tmp_path):
    """The rays of an objective without a housing were drawn outside the end of its body."""
    fit = json.loads(write_fit(tmp_path / "f.json").read_text())
    box = WhiteBox(maker="Acme", part_number="O", kind="microscope objective", fit=fit)
    scene = show._Scene(box)
    end_mm = scene.housing.sections[-1].end_radius_mm
    heights = [abs(y[0]) for beam in scene.beams for z, y in beam if z[0] > scene.housing_start]
    assert max(heights) <= end_mm
