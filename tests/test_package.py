"""The package can be imported, and its repository takes in no maker's data."""

import shutil
import subprocess
from pathlib import Path

import pytest

import whitebox_maker

REPOSITORY = Path(__file__).parents[1]


def test_package_says_what_it_is():
    """The package has a description, which the documentation shows."""
    assert "white box" in whitebox_maker.__doc__


@pytest.mark.skipif(
    not (shutil.which("git") and (REPOSITORY / ".git").exists()), reason="not a git repository"
)
def test_what_a_user_makes_in_this_folder_is_not_committed():
    """The README has users work here. Rays traced through a maker's lens, and the fit to them,
    would once have been added by ``git add .``."""
    made = [
        *("Lens.zar", "Lens.Zmx", "Lens.ZBB", "Lens.zos", "Lens.Step", "Acme/Lens.stp"),
        *("Lens-plan/plan.json", "Lens-plan/probe.json", "Lens/samples/samples.npz"),
        *("Lens/samples/info.json", "Lens/samples/405-618nm/info.json", "Lens/fit.json"),
        *("Lens/samples/superseded/run_2026-12-28/samples.npz", "Lens/housing.json"),
        *("Lens/facts.toml", "Lens/done.json", "Lens/housing.png", "SL50.json"),
        *("Lens.housing.json", "Lens.housing.png", "Acme_SL-50.raycrafter-whitebox"),
        "Acme_SL-50.png",
    ]
    command = ["git", "-c", "core.ignoreCase=false", "check-ignore", "--no-index", *made]
    found = subprocess.run(command, cwd=REPOSITORY, capture_output=True, text=True, check=False)
    assert set(made) - set(found.stdout.split()) == set()

    tracked = ["git", "ls-files", "-ci", "--exclude-standard"]
    assert subprocess.run(tracked, cwd=REPOSITORY, capture_output=True, check=True).stdout == b""
