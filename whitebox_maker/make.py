"""From the maker's files to a finished white box in one command.

    whitebox-maker make <maker's Zemax file> [<STEP file>] --maker Acme --part-number SL-50 ...

The steps are those of ``sample``, ``fit``, ``housing`` and ``build``. Everything is kept in one
folder. The first thing that cannot be settled stops it with a message; the same command, with what
was missing, goes on from there. ``done.json`` in the folder says what each step was made from, so
that a step is repeated only if that has changed. What can be asked is asked before the sampling,
as that takes longest.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from whitebox_maker import build, fit_blackbox, sample_blackbox
from whitebox_maker import facts as lens_facts
from whitebox_maker.facts import FactsError
from whitebox_maker.housing import from_json, from_step
from whitebox_maker.housing_outline import Housing
from whitebox_maker.sampling_plan import Asked
from whitebox_maker.white_box_file import WhiteBox
from whitebox_maker.zemax_archive import black_box_beside, is_archive, sha256_of

SAMPLES, FIT, HOUSING = "samples", "fit.json", "housing.json"
HOUSING_PICTURE, FACTS, DONE = "housing.png", "facts.toml", "done.json"


class Folder:
    """The folder of one lens, and what each step in it was made from."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.record = path / DONE
        self.done: dict[str, Any] = {}
        if self.record.is_file():
            try:
                self.done = json.loads(self.record.read_text(encoding="utf-8"))
            except ValueError:  # cut short: nothing is known to be done, so all is done again
                print(f"{self.record} is damaged, so every step is done again.")

    def step(self, name: str, made_from: dict[str, Any], result: Path, work: Callable[[], None]):
        """Do a step, unless its result is there and was made from the same."""
        made_from = json.loads(json.dumps(made_from))  # as it will be read back
        if result.exists() and self.done.get(name) == made_from:
            print(f"== {name}: done already ({result})")
            return
        print(f"== {name}")
        self.done.pop(name, None)
        self._write()
        work()
        self.done[name] = made_from
        self._write()

    def _write(self) -> None:
        self.record.write_text(json.dumps(self.done, indent=1), encoding="utf-8")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The options of the ``make`` command, but for those it shares with ``sample``."""
    parser.add_argument("step_file", type=Path, nargs="?", help="the maker's STEP file, if any")
    parser.add_argument(
        "--folder", type=Path, help="where to work (default: a folder named after the maker's file)"
    )
    build.add_output_arguments(parser)
    lens_facts.add_options(parser)


def run(options: argparse.Namespace, asked: Asked) -> int:
    """The ``make`` command; return the exit status."""
    maker_file: Path = options.maker_file
    if not maker_file.is_file():
        raise ValueError(f"there is no file {maker_file}. Give the path to the maker's Zemax file.")
    # These stop if it is not a Zemax file, or its black box is not there
    black_box = None if is_archive(maker_file) else black_box_beside(maker_file, options.black_box)
    asked.check()
    step_file: Path | None = options.step_file
    if step_file and not step_file.is_file():
        raise ValueError(f"there is no file {step_file}. Give the path to the maker's STEP file.")
    folder = Folder(options.folder or Path(maker_file.stem))
    given = _facts(options, folder)

    housing = _housing(folder, step_file) if step_file else None
    sampled_from = {"maker_file_sha256": sha256_of(maker_file), "asked": asdict(asked)}
    if black_box:
        sampled_from["black_box_sha256"] = sha256_of(black_box)
    if options.lens_file:
        sampled_from["lens_file"] = options.lens_file
    samples = folder.path / SAMPLES

    def sample() -> None:
        status = sample_blackbox.run(
            maker_file,
            samples,
            name=given["part_number"],
            asked=asked,
            black_box=options.black_box,
            lens_file_name=options.lens_file,
        )
        if status:
            raise ValueError("the lens was not sampled. The reason is above.")

    folder.step("sampling in OpticStudio", sampled_from, samples, sample)

    fit_path = folder.path / FIT
    folder.step("fit", {"samples": sampled_from}, fit_path, lambda: _fit(samples, fit_path))

    print("== white box")
    fit_content, fit = build.read_fit(fit_path)
    found = build.look_in_samples(samples, fit)
    build.record_maker_file(maker_file, fit, found)
    output = options.output or folder.path
    failed_too = options.even_if_the_fit_failed
    try:
        box, path = build.finish(fit_content, fit, given, found, housing, output, failed_too)
    except FactsError as error:
        picture = folder.path / HOUSING_PICTURE
        seen = f"\nThe picture of the housing is {picture}" if picture.is_file() else ""
        raise FactsError(
            f"{error}{seen}\nAdd the answer to the same command: what is done is not repeated."
        ) from error
    _picture(box, path)
    return 0


def _fit(samples: Path, fit_path: Path) -> None:
    # A fit over the limits is still written; ``build.finish`` then stops, and says what is over
    fit_blackbox.run(samples, fit_path)


def _facts(options: argparse.Namespace, folder: Folder) -> dict[str, Any]:
    """The facts given as options, over those of the text file: the one given, or the folder's.

    Raises
    ------
    FactsError
        If one that is needed is missing. A text file to fill in is then left in the folder.
    """
    in_folder = folder.path / FACTS
    if options.facts is None and in_folder.is_file():
        options.facts = in_folder
    given = lens_facts.from_options(options)
    wanted = lens_facts.missing(given)
    if wanted:
        where = options.facts or in_folder
        if not where.exists():
            where.write_text(lens_facts.template(given, {}), encoding="utf-8", newline="\n")
        raise FactsError(
            f"still needed about this lens. Fill it in in {where}, or add it to the command, and "
            f"run the same command again:\n{lens_facts.ask_for(wanted)}"
        )
    return given


def _housing(folder: Folder, step_file: Path) -> tuple[Housing, bool]:
    """The housing read from the STEP file, end for end as the file has it."""
    outline, picture = folder.path / HOUSING, folder.path / HOUSING_PICTURE

    def read() -> None:
        housing, profile, notes = from_step(step_file)
        print("\n".join(notes))
        outline.write_text(housing.to_json(), encoding="utf-8", newline="\n")
        try:
            from whitebox_maker.housing_preview import draw

            draw(housing, picture, profile, ends=("left", "right"))
        except ImportError:
            return
        print(f"Picture of the housing: {picture}")

    folder.step("housing", {"step_file_sha256": sha256_of(step_file)}, outline, read)
    return from_json(outline.read_text(encoding="utf-8")), False


def _picture(box: WhiteBox, path: Path) -> None:
    """Draw the finished white box beside its file."""
    picture = path.with_suffix(".png")
    try:
        from whitebox_maker.show import draw

        draw(box, picture)
    except ImportError:
        print('No picture: install the drawing part with pip install ".[step]".')
        return
    print(f"Picture written to {picture}. Please look at it: is each end where it belongs?")
