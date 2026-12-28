"""Putting a white box together: what is asked, what is doubted, and what is written."""

import pytest
from made_up import housing, write_fit, write_samples

from whitebox_maker import build as whitebox_build
from whitebox_maker import cli
from whitebox_maker.housing_outline import Housing, Section
from whitebox_maker.white_box_file import read_white_box

NAMED = ["--maker", "Acme", "--part-number", "SL-50", "--kind", "scan lens"]
FILE = "Acme_SL-50.raycrafter-whitebox"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder with the fit and a housing as long as the lens, which is where we are."""
    monkeypatch.chdir(tmp_path)
    write_fit(tmp_path / "fit.json")
    (tmp_path / "h.json").write_text(housing().to_json(), encoding="utf-8")
    return tmp_path


def build(capsys, *options: str) -> tuple[int, str]:
    """Run the command; return its status and all it said."""
    status = cli.main(["build", "fit.json", *options])
    said = capsys.readouterr()
    return status, said.out + said.err


def test_a_fit_a_housing_and_three_facts_are_enough(folder, capsys):
    status, said = build(capsys, *NAMED, "--housing", "h.json")

    assert status == 0 and "NOTE" not in said
    box = read_white_box(folder / FILE)
    assert box.housing == housing() and box.housing_ends_behind_mm == 0.0
    assert box.verdict == "pass" and box.maker_files[0].name == "made_up.zar"


def test_what_is_missing_is_asked_for(folder, capsys):
    status, said = build(capsys, "--maker", "Acme")
    assert status == 1 and "--part-number" in said and "--kind" in said
    assert "--maker" not in said and not (folder / FILE).exists()


def test_a_housing_of_another_length_needs_to_know_which_end_fits(folder, capsys):
    (folder / "h.json").write_text(housing(36.0).to_json(), encoding="utf-8")
    status, said = build(capsys, *NAMED, "--housing", "h.json")
    assert status == 1 and "6.00 mm longer" in said and "--housing-fits B" in said

    for options, behind in (
        (["--housing-fits", "B"], 0.0),
        (["--housing-fits", "A"], 6.0),
        (["--housing-ends-behind-mm", "-1.5"], -1.5),
    ):
        assert build(capsys, *NAMED, "--housing", "h.json", *options)[0] == 0
        assert read_white_box(folder / FILE).housing_ends_behind_mm == behind

    both = ["--housing-fits", "A", "--housing-ends-behind-mm", "1"]
    assert "not both" in build(capsys, *NAMED, "--housing", "h.json", *both)[1]


def test_a_housing_that_seems_the_wrong_way_round_is_doubted_and_can_be_turned(folder, capsys):
    narrow = housing(front_radius_mm=10.5)
    (folder / "h.json").write_text(narrow.reversed().to_json(), encoding="utf-8")
    assert "wrong way round" in build(capsys, *NAMED, "--housing", "h.json")[1]

    turned = [*NAMED, "--housing", "h.json", "--housing-light-enters", "right"]
    assert "NOTE" not in build(capsys, *turned)[1]
    assert read_white_box(folder / FILE).housing == narrow


def test_the_housing_of_another_lens_is_doubted(folder, capsys, monkeypatch):
    """Light wider than either end once "settled" which way round the housing of another lens is."""
    tiny = Housing((Section(0.0, 10.0, 3.0, 3.0), Section(10.0, 20.0, 5.0, 5.0)), "silver")
    monkeypatch.setattr(whitebox_build, "from_step", lambda _path: (tiny, None, []))
    (folder / "tiny.step").write_bytes(b"")
    options = [*NAMED, "--housing", "tiny.step", "--housing-fits", "B"]
    status, said = build(capsys, *options)
    assert status == 1 and "which way round" in said and "STEP file of the same lens?" in said

    status, said = build(capsys, *options, "--housing-light-enters", "left")
    assert status == 0 and "Light goes wider than the housing" in said
    assert "glass would stick out" in said


def test_the_samples_say_what_the_makers_file_has(folder, capsys):
    (folder / "made_up.zar").write_bytes(b"box")
    write_samples(
        folder / "s",
        folder / "made_up.zar",
        settings_as_authored={"aperture_type": "FloatByStopSize"},
    )
    options = ["--samples", "s", "--maker-file", "made_up.zar"]
    status, said = build(capsys, *NAMED, *options)
    assert status == 0 and "maker_field_deg: 10" in said
    box = read_white_box(folder / FILE)
    assert box.maker_field_deg == 10.0 and box.input_stop_radius_mm == 4.0
    assert len(box.maker_files) == 1 and len(box.maker_files[0].sha256) == 64

    # what the user says wins
    build(capsys, *NAMED, *options, "--maker-field-deg", "8")
    assert read_white_box(folder / FILE).maker_field_deg == 8.0

    (folder / "made_up.zar").write_bytes(b"another box")
    assert "not the file that was sampled" in build(capsys, *NAMED, *options)[1]


def test_samples_or_files_of_another_lens_are_refused(folder, capsys):
    write_samples(folder / "s", archive="other.zar")
    assert "same lens" in build(capsys, *NAMED, "--samples", "s")[1]
    (folder / "other.zar").write_bytes(b"")
    assert "the fit was made from made_up.zar" in build(capsys, "--maker-file", "other.zar")[1]


@pytest.mark.parametrize(
    ("options", "said"),
    [
        (["--maker-field-deg", "30"], "--field-deg 30"),
        (["--input-stop-radius-mm", "8"], "Is it a diameter?"),
        (["--numerical-aperture", "0.5"], "needs a beam 50 mm wide"),
        (["--cover-glass-mm", "0.17"], "not an objective"),
        (["--transmission", "400:0.9", "500:0.9"], "wavelengths that the fit does not have"),
        (["--coated-for-nm", "532"], "532 nm"),
        (["--housing-colour", "blue"], "no housing"),
    ],
)
def test_what_does_not_go_together_is_said_but_written(folder, capsys, options, said):
    status, printed = build(capsys, *NAMED, *options)
    assert status == 0 and said in printed and (folder / FILE).exists()


def test_the_makers_name_is_not_given_twice(folder, capsys):
    named = ["--maker", "Acme", "--part-number", "Acme SL-50", "--kind", "other"]
    assert "begins with the maker's name" in build(capsys, *named)[1]


def test_a_fit_that_failed_is_only_written_when_asked(folder, capsys):
    path = folder / "fit.json"
    path.write_text(path.read_text().replace('"image_max_mm": 1e-06', '"image_max_mm": 0.5'))
    status, said = build(capsys, *NAMED)
    assert status == 1 and "not close enough" in said and not (folder / FILE).exists()

    assert build(capsys, *NAMED, "--even-if-the-fit-failed")[0] == 0
    assert read_white_box(folder / FILE).verdict == "fail"


def test_the_template_can_be_filled_in_and_used(folder, capsys):
    write_samples(folder / "s")
    status, _said = build(capsys, "--samples", "s", "--template", "lens.toml", "--maker", "Acme")
    text = (folder / "lens.toml").read_text(encoding="utf-8")
    assert status == 0 and 'maker = "Acme"' in text and "\nmaker_field_deg = 10.0" in text
    assert max(map(len, text.splitlines())) <= 100

    assert "--part-number" in build(capsys, "--facts", "lens.toml")[1]
    text = text.replace('part_number = ""', 'part_number = "SL-50"')
    text = text.replace('kind = ""', 'kind = "scan lens"')
    text = text.replace("# transmission = ", "transmission = ")
    (folder / "lens.toml").write_text(text, encoding="utf-8")
    assert build(capsys, "--facts", "lens.toml")[0] == 0
    assert read_white_box(folder / FILE).transmission.values == (0.86, 0.86)

    assert "is there already" in build(capsys, "--template", "lens.toml")[1]


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ('makr = "Acme"', "Did you mean maker?"),
        ("maker = Acme", "double quotes"),
        ('numerical_aperture = "0.5"', "must be a number"),
        ("transmission = [[800, 86]]", "86 % is 0.86"),
        ('kind = "telescope"', "must be one of"),
    ],
)
def test_mistakes_in_the_text_file_are_named(folder, capsys, text, said):
    (folder / "lens.toml").write_text(text, encoding="utf-8")
    status, printed = build(capsys, "--facts", "lens.toml")
    assert status == 1 and said in printed


def test_a_file_that_is_not_a_fit_is_refused(folder, capsys):
    (folder / "fit.json").write_text("{}")
    assert "not a fit made by" in build(capsys, *NAMED)[1]
