"""What the command line says when it cannot go on."""

import subprocess
import sys
from types import SimpleNamespace

import pytest

from whitebox_maker import cli, sample_blackbox


def test_it_runs_as_a_module():
    done = subprocess.run(
        [sys.executable, "-m", "whitebox_maker", "--help"], capture_output=True, text=True
    )
    assert done.returncode == 0 and "sample" in done.stdout and "fit" in done.stdout


def test_fit_says_where_the_samples_should_be(tmp_path, capsys):
    assert cli.main(["fit", str(tmp_path / "nothing"), str(tmp_path / "fit.json")]) == 1
    assert "output folder of whitebox-maker sample" in capsys.readouterr().err


def test_fit_says_that_the_probe_is_missing(tmp_path, capsys):
    (tmp_path / "info.json").write_text("{}")
    assert cli.main(["fit", str(tmp_path), str(tmp_path / "fit.json")]) == 1
    assert "--probe" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "arguments", "said"),
    [
        ("missing.zar", [], "there is no file"),
        ("lens.zmx", [], "no .ZBB file"),
        ("lens.step", [], "not a Zemax file"),
        ("lens.zar", ["--from-nm", "0.92"], "in nanometres"),
        ("lens.zar", ["--from-nm", "1300", "--to-nm", "800"], "swap them"),
        ("lens.zar", ["--beam-mm", "0"], "diameter in mm"),
    ],
)
def test_sample_says_what_is_wrong_before_opening_zemax(tmp_path, capsys, name, arguments, said):
    if not name.startswith("missing"):
        (tmp_path / name).write_bytes(b"")
    command = ["sample", str(tmp_path / name), str(tmp_path / "out"), *arguments]
    assert cli.main(command) == 1
    assert said in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_sample_says_that_it_needs_windows(tmp_path, capsys, monkeypatch):
    (tmp_path / "lens.zar").write_bytes(b"")
    monkeypatch.setattr(sample_blackbox.sys, "platform", "linux")
    assert cli.main(["sample", str(tmp_path / "lens.zar"), str(tmp_path / "out")]) == 1
    assert "Windows" in capsys.readouterr().err


def test_the_housing_command_takes_its_own_options(tmp_path, capsys):
    assert cli.main(["housing", "--reversed", str(tmp_path / "missing.json")]) == 1
    assert "There is no file" in capsys.readouterr().err

    with pytest.raises(SystemExit):
        cli.main(["housing", "--help"])
    assert "usage: whitebox-maker housing" in capsys.readouterr().out


def test_sample_says_that_opticstudio_did_not_start(tmp_path, capsys, monkeypatch):
    """A .NET error is no Python error of a known kind, and ended in a traceback."""

    class LicenceError(Exception):
        pass

    def connect(_mode):
        raise LicenceError("no licence")

    zospy = SimpleNamespace(ZOS=lambda: SimpleNamespace(connect=connect))
    monkeypatch.setitem(sys.modules, "zospy", zospy)
    monkeypatch.setattr(sample_blackbox.sys, "platform", "win32")
    (tmp_path / "lens.zar").write_bytes(b"")
    assert cli.main(["sample", str(tmp_path / "lens.zar"), str(tmp_path / "out")]) == 1
    said = capsys.readouterr().err
    assert "did not start: no licence" in said and "Close it" in said


def test_stopping_it_by_hand_is_not_an_error_report(tmp_path, capsys, monkeypatch):
    def stopped(*_arguments):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.fit_blackbox, "run", stopped)
    assert cli.main(["fit", str(tmp_path), str(tmp_path / "fit.json")]) == 1
    assert "Stopped" in capsys.readouterr().err
