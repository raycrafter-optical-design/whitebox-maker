"""Open a maker's lens file for OpticStudio, and give it the black box the file uses.

A black-box lens is a ``.ZBB`` file that Zemax traces through without showing what is inside.
Makers ship it either in a Zemax archive (``.zar``) with the lens file (``.zmx``) that uses it,
or loose beside the lens file (with a ``.ZDA``, if there is one). Zemax finds a ``.ZBB`` only in
the ``BlackBoxes`` folder of its data folder. Zemax's own archive tool unpacks the lens file into
the folder it is given, but sends the ``.ZBB`` (and the glass and coating files) straight to its
data folders, and with "no overwrite" leaves a file of the same name already there alone. So
opening an archive is: unpack it, check that each box it lists is in ``BlackBoxes`` (copying any
that was unpacked beside the lens file instead) and record a fingerprint of the box Zemax will
trace, then load the lens file.

Which box was traced can be recorded, not proved to be the archive's: that would need unpacking
the archive over the box already installed. Where one of the same name was there before, the user
is told (``already_there``); ``info.json`` keeps each box's SHA-256 so that runs can be compared.

The maker's own files are never changed: they are copied or unpacked to a temporary folder (Zemax
writes beside the file it loads). Nothing here reads or alters the contents of a black box.
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ARCHIVE_SUFFIX = ".zar"
BLACK_BOX_SUFFIX = ".zbb"
DATA_SUFFIX = ".zda"
LENS_FILE_SUFFIXES = (".zmx", ".zos")


def sha256_of(path: Path) -> str:
    """The SHA-256 of a file, as hex: which file made a run."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_archive(maker_file: Path) -> bool:
    """Whether ``maker_file`` is a Zemax archive, rather than a loose lens file.

    Raises
    ------
    ValueError
        If it is neither.
    """
    suffix = maker_file.suffix.lower()
    if suffix not in (ARCHIVE_SUFFIX, *LENS_FILE_SUFFIXES):
        raise ValueError(
            f"{maker_file.name} is not a Zemax file this can open. Give the maker's archive "
            "(.zar) or lens file (.zmx or .zos)."
        )
    return suffix == ARCHIVE_SUFFIX


def black_box_beside(lens_file: Path, black_box: Path | None = None) -> Path:
    """The ``.ZBB`` of a loose lens file: ``black_box`` if given, else the one in the lens file's
    folder with its name, else the only one there.

    Raises
    ------
    ValueError
        If there is no such file, or several to choose from.
    """
    if black_box is not None:
        if not black_box.is_file():
            raise ValueError(f"there is no black box file {black_box}.")
        return black_box
    found = sorted(
        path for path in lens_file.parent.iterdir() if path.suffix.lower() == BLACK_BOX_SUFFIX
    )
    same_name = [path for path in found if path.stem.lower() == lens_file.stem.lower()]
    if same_name:
        return same_name[0]
    if len(found) == 1:
        return found[0]
    how_many = "no .ZBB file" if not found else "several .ZBB files"
    raise ValueError(
        f"there is {how_many} beside {lens_file.name}. Put the maker's black box in the same "
        "folder, or name it with --black-box."
    )


def restore_archive(oss: Any, archive: Path, folder: Path) -> dict[str, Any]:
    """Unpack ``archive`` into ``folder`` with Zemax's own tool, overwriting nothing.

    Parameters
    ----------
    oss : ZOSPy optical system
        Gives Zemax's tools.
    archive : pathlib.Path
        The ``.zar`` file.
    folder : pathlib.Path
        An existing, empty folder.

    Returns
    -------
    dict
        Zemax's status, the files the archive lists, its error message and the files restored.
    """
    tool = oss.Tools.OpenRestoreZAR()
    try:
        status = str(tool.SetFileName(str(archive.resolve())))
        names = [str(tool.GetFileNameInArchive(i)) for i in range(tool.NumberOfFilesInArchive)]
        tool.SetOutputFolder(str(folder))
        tool.SetFilesNoOverwrite()
        tool.RunAndWaitForCompletion()
        error = tool.ErrorMessage
        return {
            "status": status,
            "files_in_archive": names,
            "error": None if error is None else str(error),
            "restored": sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")),
        }
    finally:
        tool.Close()


def black_box_folder(zos: Any) -> Path:
    """The folder where Zemax looks for ``.ZBB`` files: ``BlackBoxes`` in its data folder."""
    return Path(str(zos.Application.ZemaxDataDir)) / "BlackBoxes"


def installed_boxes(zos: Any) -> set[str]:
    """The names, in small letters, of the black boxes that Zemax has now."""
    folder = black_box_folder(zos)
    return {path.name.lower() for path in folder.iterdir()} if folder.is_dir() else set()


def black_boxes_for_zemax(
    restored: Path, boxes: Path, files_in_archive: list[str]
) -> dict[str, list[Any]]:
    """Make sure Zemax has every black box an archive lists, and record which ones it will trace.

    Zemax's archive tool normally installs a box in ``boxes`` itself. A ``.ZBB`` unpacked beside
    the lens file instead is copied there; one of the same name and other contents already there
    is never replaced, and stops this.

    Parameters
    ----------
    restored : pathlib.Path
        The folder the archive was unpacked into.
    boxes : pathlib.Path
        Zemax's ``BlackBoxes`` folder (``black_box_folder``).
    files_in_archive : list of str
        The names the archive lists (``restore_archive``'s ``files_in_archive``).

    Returns
    -------
    dict
        ``placed``: names copied by this function; ``in_zemax``: for each box the archive lists,
        its ``name``, ``bytes`` and ``sha256`` as found in ``boxes``.

    Raises
    ------
    RuntimeError
        If a box unpacked beside the lens file differs from the one of that name in ``boxes``, or
        a box the archive lists is not in ``boxes``.
    """
    placed = []
    for source in sorted(restored.rglob("*")):
        if source.suffix.lower() != BLACK_BOX_SUFFIX:
            continue
        target = boxes / source.name
        if not target.exists():
            boxes.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            placed.append(source.name)
        elif target.read_bytes() != source.read_bytes():
            raise RuntimeError(
                f"{target} differs from the {source.name} in the archive. Zemax would trace "
                "the one already there: move it aside, then run again."
            )

    in_zemax = []
    for name in files_in_archive:
        if Path(name).suffix.lower() != BLACK_BOX_SUFFIX:
            continue
        installed = boxes / Path(name).name
        if not installed.exists():
            raise RuntimeError(
                f"the archive lists {name}, but Zemax did not put it in {boxes}. Unpack the archive "
                "in OpticStudio (File > Load Archive), then run this again."
            )
        in_zemax.append(
            {
                "name": installed.name,
                "bytes": installed.stat().st_size,
                "sha256": sha256_of(installed),
            }
        )
    return {"placed": placed, "in_zemax": in_zemax}


def lens_file_in(restored: Path, name: str | None = None) -> Path:
    """The lens file unpacked from an archive.

    Parameters
    ----------
    restored : pathlib.Path
        The folder the archive was unpacked into.
    name : str, optional
        The file's name (``zmx`` in the settings). Without it, the archive must hold one lens file.

    Raises
    ------
    RuntimeError
        If there is not exactly one such file.
    """
    files = [path for path in restored.rglob("*") if path.suffix.lower() in LENS_FILE_SUFFIXES]
    if name is not None:
        files = [path for path in files if path.name.lower() == name.lower()]
    if len(files) != 1:
        found = sorted(path.name for path in restored.rglob("*"))
        wanted = name or "one lens file (name it with --lens-file)"
        raise RuntimeError(f"expected {wanted} in the archive; it holds {found}")
    return files[0]


def file_record(path: Path) -> dict[str, Any]:
    """A file's name, size and SHA-256, for ``info.json``."""
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": sha256_of(path)}


def stage_loose_files(
    lens_file: Path, black_box: Path, folder: Path
) -> tuple[Path, Path, dict[str, Any]]:
    """Copy a loose download to ``folder``: the lens file and its ``.ZDA`` (the one of the same
    name, if there is one) into ``folder / "lens"``, the ``.ZBB`` into ``folder / "box"`` (the
    staging place ``black_boxes_for_zemax`` takes it from).

    Returns
    -------
    tuple
        The lens folder, the box folder, and the record of the files copied (name, size and
        SHA-256 of each, by kind: ``zmx``, ``zbb``, ``zda``).
    """
    lens_folder, box_folder = folder / "lens", folder / "box"
    lens_folder.mkdir(parents=True)
    box_folder.mkdir()
    files = {"zmx": lens_file, "zbb": black_box}
    for path in sorted(lens_file.parent.iterdir()):
        if path.suffix.lower() == DATA_SUFFIX and path.stem.lower() == lens_file.stem.lower():
            files["zda"] = path
    record = {}
    for kind, path in files.items():
        shutil.copyfile(path, (box_folder if kind == "zbb" else lens_folder) / path.name)
        record[kind] = file_record(path)
    return lens_folder, box_folder, record


def stage_maker_lens_file(
    zos: Any,
    oss: Any,
    maker_file: Path,
    folder: Path,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """The maker's lens file, unpacked or copied into ``folder``, with its black box given to
    Zemax, and the record of what was done.

    Raises
    ------
    RuntimeError
        If the archive cannot be unpacked, or a black box is not in Zemax's folder or differs
        from the maker's of the same name. Zemax is then given a new, empty system.
    ValueError
        If ``maker_file`` or its black box cannot be used (``is_archive``, ``black_box_beside``).
    """
    try:
        if is_archive(maker_file):
            restored = folder / "restored"
            restored.mkdir()
            before = installed_boxes(zos)
            record = {"zar": maker_file.name, "zar_sha256": sha256_of(maker_file)}
            record.update(restore_archive(oss, maker_file, restored))
            listed = record["files_in_archive"]
            box_source = restored
            wanted = lens_file_name
        else:
            box = black_box_beside(maker_file, black_box)
            restored, box_source, loose = stage_loose_files(maker_file, box, folder)
            record = {"loose_files": loose}
            listed = [box.name]
            wanted = maker_file.name
        record["black_boxes"] = black_boxes_for_zemax(box_source, black_box_folder(zos), listed)
        if is_archive(maker_file):  # a loose box has been compared with the one that was there
            boxes = [box["name"] for box in record["black_boxes"]["in_zemax"]]
            record["black_boxes"]["already_there"] = [n for n in boxes if n.lower() in before]
        lens_file = lens_file_in(restored, wanted)
        record["lens_file"] = lens_file.name
        return lens_file, record
    except RuntimeError as error:
        oss.new()
        raise RuntimeError(f"{maker_file.name}: {error}") from error


@contextlib.contextmanager
def opened_lens_file(
    zos: Any,
    oss: Any,
    maker_file: Path,
    black_box: Path | None = None,
    lens_file_name: str | None = None,
) -> Iterator[tuple[Path, dict[str, Any]]]:
    """The lens file of a maker's download, unpacked from its archive or copied from its loose
    files into a temporary folder.

    Used as ``with opened_lens_file(...) as (source, record):``. For an archive ``record`` has
    its name and SHA-256 and what Zemax did; for loose files, ``loose_files`` (name, size and
    SHA-256 of each). Either way ``black_boxes`` records the box Zemax will trace. Zemax is given
    a new, empty system on the way out, so that it lets go of the files before they are removed.

    Parameters
    ----------
    zos, oss
        ZOSPy's connection and optical system.
    maker_file : pathlib.Path
        The maker's archive (``.zar``) or lens file.
    black_box : pathlib.Path, optional
        The ``.ZBB`` of a loose lens file, if it is not found beside it.
    lens_file_name : str, optional
        Which lens file of an archive that holds more than one.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        source, record = stage_maker_lens_file(
            zos, oss, maker_file, Path(temporary), black_box, lens_file_name
        )
        try:
            yield source, record
        finally:
            oss.new()
