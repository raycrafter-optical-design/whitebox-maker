"""The ``whitebox-maker`` command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from whitebox_maker import fit_blackbox, housing, sample_blackbox
from whitebox_maker.sampling_plan import Asked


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
    sample.add_argument(
        "--from-nm",
        type=float,
        help="shortest wavelength you use the lens at (default: the shortest in the maker's file)",
    )
    sample.add_argument(
        "--to-nm",
        type=float,
        help="longest wavelength you use the lens at (default: the longest in the maker's file)",
    )
    sample.add_argument(
        "--include-nm",
        type=float,
        nargs="+",
        default=[],
        metavar="NM",
        help="also sample exactly these wavelengths (any others in the range are interpolated)",
    )
    sample.add_argument(
        "--field-deg",
        type=float,
        help="largest angle to the axis at which light enters (default: found by tracing)",
    )
    sample.add_argument(
        "--beam-mm",
        type=float,
        help="width of the widest beam at the front of the lens, with any walk off the centre "
        "(default: some more than the maker's file has)",
    )
    sample.add_argument("--name", help="the lens's name (default: the file's name)")
    sample.add_argument("--black-box", type=Path, help="the .ZBB, if it is not beside the .zmx")
    sample.add_argument("--lens-file", help="which lens file of an archive that holds several")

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
    # Listed here for --help; ``main`` hands its arguments to ``housing.main`` as they are
    commands.add_parser("housing", help="the outline of the lens's housing, from a STEP file")
    return top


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
                asked=Asked(
                    from_nm=arguments.from_nm,
                    to_nm=arguments.to_nm,
                    include_nm=tuple(arguments.include_nm),
                    field_deg=arguments.field_deg,
                    beam_mm=arguments.beam_mm,
                ),
                plan_only=arguments.plan_only,
                black_box=arguments.black_box,
                lens_file_name=arguments.lens_file,
            )
        return fit_blackbox.run(
            arguments.samples, arguments.fit_file, arguments.probe, arguments.transfer_order
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
