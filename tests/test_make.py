"""All of it in one command, with stand-ins for OpticStudio and for the STEP reader."""

import json

import pytest
from made_up import housing, write_fit, write_samples

from whitebox_maker import cli, make
from whitebox_maker.housing_step import HousingError
from whitebox_maker.white_box_file import read_white_box

FILE = "Acme_SL-50.raycrafter-whitebox"


@pytest.fixture
def steps(tmp_path, monkeypatch):
    """The steps that were really done, in order; the maker's files are in the current folder."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "made_up.zar").write_bytes(b"box")
    (tmp_path / "made_up.step").write_bytes(b"step")
    done = []

    def sample(maker_file, output, name, asked, **_options):
        done.append(f"sample {name} {asked.field_deg}")
        write_samples(output, maker_file)
        return 0

    def fit(_samples, output):
        done.append("fit")
        write_fit(output)
        return 0

    def from_step(_path):
        done.append("housing")
        return housing(36.0, front_radius_mm=14.0), None, ["read"]

    monkeypatch.setattr(make.sample_blackbox, "run", sample)
    monkeypatch.setattr(make.fit_blackbox, "run", fit)
    monkeypatch.setattr(make, "from_step", from_step)
    return done


def run(capsys, *options: str) -> tuple[int, str]:
    status = cli.main(["make", "made_up.zar", *options])
    said = capsys.readouterr()
    return status, said.out + said.err


def test_it_stops_at_each_question_and_goes_on_from_there(steps, tmp_path, capsys):
    status, said = run(capsys, "made_up.step", "--maker", "Acme")
    assert status == 1 and "--part-number" in said and "facts.toml" in said
    assert steps == []  # asked before anything that takes long

    facts = tmp_path / "made_up" / "facts.toml"
    text = facts.read_text(encoding="utf-8").replace('part_number = ""', 'part_number = "SL-50"')
    facts.write_text(text.replace('kind = ""', 'kind = "scan lens"'), encoding="utf-8")
    status, said = run(capsys, "made_up.step")
    assert status == 1 and "which way round" in said and "housing.png" in said
    assert steps == ["housing", "sample SL-50 None", "fit"]

    status, said = run(capsys, "made_up.step", "--housing-light-enters", "left")
    assert status == 1 and "6.00 mm longer" in said

    answers = ["--housing-light-enters", "left", "--housing-fits", "B"]
    status, said = run(capsys, "made_up.step", *answers)
    assert status == 0 and said.count("done already") == 3
    assert steps == ["housing", "sample SL-50 None", "fit"]
    box = read_white_box(tmp_path / "made_up" / FILE)
    assert box.maker_field_deg == 10.0 and box.maker_files[0].sha256
    assert (tmp_path / "made_up" / "Acme_SL-50.png").stat().st_size > 10_000


NAMED = ["--maker", "Acme", "--part-number", "SL-50", "--kind", "scan lens"]


def test_another_field_is_sampled_and_fitted_again(steps, capsys):
    assert run(capsys, *NAMED)[0] == 0
    assert run(capsys, *NAMED, "--field-deg", "20")[0] == 0
    assert steps == ["sample SL-50 None", "fit", "sample SL-50 20.0", "fit"]


def test_another_lens_file_of_the_archive_is_sampled_again(steps, capsys):
    """It once took the samples of the first lens file for those of the second."""
    assert run(capsys, *NAMED, "--lens-file", "a.zmx")[0] == 0
    assert run(capsys, *NAMED, "--lens-file", "a.zmx")[0] == 0 and len(steps) == 2
    assert run(capsys, *NAMED, "--lens-file", "b.zmx")[0] == 0 and len(steps) == 4


def test_a_loose_lens_file_is_sampled_again_when_its_black_box_has_changed(steps, tmp_path, capsys):
    (tmp_path / "made_up.zmx").write_bytes(b"lens")
    command = ["make", "made_up.zmx", *NAMED]
    assert cli.main(command) == 1
    assert "no .ZBB file beside" in capsys.readouterr().err and steps == []

    (tmp_path / "made_up.ZBB").write_bytes(b"box")
    cli.main(command)
    cli.main(command)
    assert steps == ["sample SL-50 None", "fit"]
    (tmp_path / "made_up.ZBB").write_bytes(b"a newer box")
    cli.main(command)
    assert len(steps) == 4


def test_a_damaged_record_of_what_is_done_does_not_stop_it(steps, tmp_path, capsys):
    assert run(capsys, *NAMED)[0] == 0
    (tmp_path / "made_up" / "done.json").write_text('{"fit": ')
    status, said = run(capsys, *NAMED)
    assert status == 0 and "every step is done again" in said and len(steps) == 4


def test_a_sampling_that_failed_is_tried_again(steps, capsys, monkeypatch, tmp_path):
    good = make.sample_blackbox.run

    def fails(_maker_file, output, **_options):
        output.mkdir(parents=True)
        return 1

    monkeypatch.setattr(make.sample_blackbox, "run", fails)
    status, said = run(capsys, *NAMED)
    assert status == 1 and "was not sampled" in said

    monkeypatch.setattr(make.sample_blackbox, "run", good)
    assert run(capsys, *NAMED)[0] == 0 and steps == ["sample SL-50 None", "fit"]
    done = json.loads((tmp_path / "made_up" / "done.json").read_text())
    assert str(tmp_path) not in json.dumps(done)


def test_a_bad_step_file_stops_it_before_the_sampling(steps, capsys, monkeypatch):
    def refuse(_path):
        raise HousingError("This is not a STEP file.")

    monkeypatch.setattr(make, "from_step", refuse)
    status, said = run(capsys, "made_up.step", *NAMED)
    assert status == 1 and "not a STEP file" in said and steps == []
