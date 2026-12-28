"""The ``whitebox-maker`` command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from whitebox_maker import build, fit_blackbox, housing, make, sample_blackbox
from whitebox_maker.housing_outline import HousingError
from whitebox_maker.sampling_plan import Asked
from whitebox_maker.white_box_file import read_white_box


def parser() -> argparse.ArgumentParser:
    """The command line's options."""
    top = argparse.ArgumentParser(
        prog="whitebox-maker",
        description="Make a white box for RayCrafter from a maker's Zemax black box.",
    )
    commands = top.add_subparsers(dest="command", required=True)

    sample = commands.add_parser(
        "sample",
        help="trace rays through the black box (needs OpticStudio, on Windows)",
        description="Trace rays through the maker's black box in OpticStudio and save them.",
    )
    sample.add_argument("maker_file", type=Path, help="the maker's .zar, or .zmx with its .ZBB")
    sample.add_argument("output", type=Path, help="folder for the samples")
    sample.add_argument(
        "--plan-only",
        action="store_true",
        help="say what would be sampled, how and why, and stop",
    )
    sample.add_argument("--name", help="the lens's name (default: the file's name)")
    _add_sampling_options(sample)

    fit = commands.add_parser(
        "fit",
        help="fit a white box to the samples",
        description="Fit a white box to the samples, write it and say how far it is from Zemax.",
    )
    fit.add_argument("samples", type=Path, help="the output folder of 'sample'")
    fit.add_argument("fit_file", type=Path, help="the white box to write (.json)")
    fit.add_argument("--probe", type=Path, help="probe.json (default: the one in the samples)")
    fit.add_argument(
        "--transfer-order",
        type=int,
        help="fit with this polynomial order (default: the lowest that will do)",
    )
    make_command = commands.add_parser(
        "make",
        help="all of it: from the maker's files to a finished white box",
        description="Sample, fit, read the housing and write the finished white box. It stops "
        "with a message at the first thing it cannot settle; run it again with the answer, and "
        "what is done is not repeated.",
    )
    make_command.add_argument("maker_file", type=Path, help="the maker's .zar, or .zmx")
    make.add_arguments(make_command)
    _add_sampling_options(make_command)

    build_command = commands.add_parser(
        "build",
        help="put a fit, a housing and what you know of the lens into one file",
        description="Write the finished white box, one file for the lens, from its fit, its "
        "housing and the facts about it.",
    )
    build.add_arguments(build_command)

    show = commands.add_parser(
        "show",
        help="check a finished white box and draw it",
        description="Check a finished white box, and draw the lens with light through it and its "
        "main numbers.",
    )
    show.add_argument("file", type=Path, help="a .raycrafter-whitebox file")
    show.add_argument("--output", type=Path, help="the picture to write (default: here, .png)")

    # Listed here for --help; ``main`` hands its arguments to ``housing.main`` as they are
    commands.add_parser("housing", help="the outline of the lens's housing, from a STEP file")
    return top


def _asked(arguments: argparse.Namespace) -> Asked:
    """What the user asked to have sampled."""
    return Asked(
        from_nm=arguments.from_nm,
        to_nm=arguments.to_nm,
        include_nm=tuple(arguments.include_nm),
        field_deg=arguments.field_deg,
        beam_mm=arguments.beam_mm,
    )


def _show(file: Path, output: Path | None) -> int:
    """Read a finished white box, checking it, and draw it."""
    box = read_white_box(file)
    picture = output or Path(file.stem + ".png")
    try:
        from whitebox_maker.show import draw

        draw(box, picture)
    except ImportError as error:
        raise RuntimeError(
            'drawing needs matplotlib: run pip install ".[step]" in this repository\'s folder.'
        ) from error
    print(f"{file.name} is good.\n{box.text_about}\nPicture written to {picture}")
    return 0


def _add_sampling_options(command: argparse.ArgumentParser) -> None:
    """What to sample, for ``sample`` and ``make``."""
    command.add_argument(
        "--from-nm",
        type=float,
        help="shortest wavelength you use the lens at (default: the shortest in the maker's file)",
    )
    command.add_argument(
        "--to-nm",
        type=float,
        help="longest wavelength you use the lens at (default: the longest in the maker's file)",
    )
    command.add_argument(
        "--include-nm",
        type=float,
        nargs="+",
        default=[],
        metavar="NM",
        help="also sample exactly these wavelengths (any others in the range are interpolated)",
    )
    command.add_argument(
        "--field-deg",
        type=float,
        help="largest angle to the axis at which light enters (default: found by tracing)",
    )
    command.add_argument(
        "--beam-mm",
        type=float,
        help="width of the widest beam at the front of the lens, with any walk off the centre "
        "(default: some more than the maker's file has)",
    )
    command.add_argument("--black-box", type=Path, help="the .ZBB, if it is not beside the .zmx")
    command.add_argument("--lens-file", help="which lens file of an archive that holds several")


def main(argv: Sequence[str] | None = None) -> int:
    """Run a command; return the exit status (0: done; 1: failed)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["housing"]:
        return housing.main(argv[1:])
    arguments = parser().parse_args(argv)
    try:
        if arguments.command == "sample":
            return sample_blackbox.run(
                arguments.maker_file,
                arguments.output,
                name=arguments.name,
                asked=_asked(arguments),
                plan_only=arguments.plan_only,
                black_box=arguments.black_box,
                lens_file_name=arguments.lens_file,
            )
        if arguments.command == "make":
            return make.run(arguments, _asked(arguments))
        if arguments.command == "build":
            return build.run(arguments)
        if arguments.command == "show":
            return _show(arguments.file, arguments.output)
        return fit_blackbox.run(
            arguments.samples, arguments.fit_file, arguments.probe, arguments.transfer_order
        )
    except KeyboardInterrupt:
        print("\nStopped. To go on, run the same command again.", file=sys.stderr)
        return 1
    except (HousingError, OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
