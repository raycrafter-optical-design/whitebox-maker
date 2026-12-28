"""Tests of opening a maker's file (``zemax_archive``), with a stand-in for Zemax."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from whitebox_maker import probe_blackbox, zemax_archive

LENS_FILE = "Lens_BB.ZMX"
ARCHIVE_CONTENTS = {LENS_FILE: b"lens", "Lens.ZBB": b"box", "COATING.DAT": b"coatings"}


class FakeRestoreTool:
    """Zemax's archive tool, as OpticStudio 24.1.3 behaved: the lens file goes to
    the output folder, but the black box and the other data files go to Zemax's own data folders,
    and a file of the same name already there is kept (no overwrite)."""

    def __init__(self, data_folder: Path) -> None:
        self.data_folder = data_folder
        self.NumberOfFilesInArchive = len(ARCHIVE_CONTENTS)
        self.ErrorMessage = None
        self.closed = False

    def SetFileName(self, name: str) -> bool:  # noqa: N802 (Zemax's names)
        return Path(name).exists()

    def GetFileNameInArchive(self, index: int) -> str:  # noqa: N802
        return list(ARCHIVE_CONTENTS)[index]

    def SetOutputFolder(self, folder: str) -> None:  # noqa: N802
        self.folder = Path(folder)

    def SetFilesNoOverwrite(self) -> None:  # noqa: N802
        pass

    def RunAndWaitForCompletion(self) -> None:  # noqa: N802
        for name, content in ARCHIVE_CONTENTS.items():
            if name.endswith(".ZBB"):
                target = self.data_folder / "BlackBoxes" / name
                target.parent.mkdir(parents=True, exist_ok=True)
            elif name.endswith(".DAT"):
                target = self.data_folder / "Coatings" / name
                target.parent.mkdir(parents=True, exist_ok=True)
            else:
                target = self.folder / name
            if not target.exists():
                target.write_bytes(content)

    def Close(self) -> None:  # noqa: N802
        self.closed = True


class FakeSystem:
    """The optical system: its tools, and how often it was emptied."""

    def __init__(self, data_folder: Path) -> None:
        self.tool = FakeRestoreTool(data_folder)
        self.Tools = SimpleNamespace(OpenRestoreZAR=lambda: self.tool)
        self.emptied = 0

    def new(self) -> None:
        self.emptied += 1


def archive_file(tmp_path: Path) -> Path:
    """A maker's archive."""
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "Lens.zar").write_bytes(b"archive")
    return tmp_path / "vendor" / "Lens.zar"


def stand_in_zemax(tmp_path: Path) -> tuple[SimpleNamespace, "FakeSystem"]:
    data_folder = tmp_path / "Zemax"
    zos = SimpleNamespace(Application=SimpleNamespace(ZemaxDataDir=str(data_folder)))
    return zos, FakeSystem(data_folder)


def test_a_box_unpacked_beside_the_lens_is_placed_once_and_never_replaced(tmp_path):
    restored, boxes = tmp_path / "restored", tmp_path / "BlackBoxes"
    restored.mkdir()
    (restored / "Lens.ZBB").write_bytes(b"box")
    (restored / LENS_FILE).write_bytes(b"lens")
    listed = [LENS_FILE, "Lens.ZBB"]

    found = zemax_archive.black_boxes_for_zemax(restored, boxes, listed)
    assert found["placed"] == ["Lens.ZBB"]
    assert found["in_zemax"] == [
        {"name": "Lens.ZBB", "bytes": 3, "sha256": zemax_archive.sha256_of(boxes / "Lens.ZBB")}
    ]
    assert zemax_archive.black_boxes_for_zemax(restored, boxes, listed)["placed"] == []

    (boxes / "Lens.ZBB").write_bytes(b"another maker's box of the same name")
    with pytest.raises(RuntimeError, match="differs"):
        zemax_archive.black_boxes_for_zemax(restored, boxes, listed)
    assert (boxes / "Lens.ZBB").read_bytes() == b"another maker's box of the same name"


def test_a_box_the_archive_lists_must_be_in_zemax(tmp_path):
    restored, boxes = tmp_path / "restored", tmp_path / "BlackBoxes"
    restored.mkdir()
    with pytest.raises(RuntimeError, match="did not put it in"):
        zemax_archive.black_boxes_for_zemax(restored, boxes, [LENS_FILE, "Lens.ZBB"])
    assert zemax_archive.black_boxes_for_zemax(restored, boxes, [LENS_FILE])["in_zemax"] == []


def test_the_lens_file_is_found_by_name_or_alone(tmp_path):
    (tmp_path / "a.zmx").write_bytes(b"")
    assert zemax_archive.lens_file_in(tmp_path).name == "a.zmx"
    (tmp_path / "b.ZMX").write_bytes(b"")
    assert zemax_archive.lens_file_in(tmp_path, "b.zmx").name == "b.ZMX"  # as Windows would
    with pytest.raises(RuntimeError, match="expected one lens file"):
        zemax_archive.lens_file_in(tmp_path)
    with pytest.raises(RuntimeError, match="c.zmx"):
        zemax_archive.lens_file_in(tmp_path, "c.zmx")


def test_an_archive_is_opened_and_zemax_lets_go(tmp_path):
    archive = archive_file(tmp_path)
    zos, oss = stand_in_zemax(tmp_path)

    with zemax_archive.opened_lens_file(zos, oss, archive) as (source, record):
        assert source.name == LENS_FILE and source.read_bytes() == b"lens"
        assert oss.emptied == 0

    assert oss.emptied == 1 and oss.tool.closed
    assert record["zar"] == "Lens.zar"
    assert record["zar_sha256"] == zemax_archive.sha256_of(archive)
    assert record["files_in_archive"] == list(ARCHIVE_CONTENTS)
    # Zemax installed the box itself; what is recorded is the box it will trace
    assert record["black_boxes"]["placed"] == []
    installed = tmp_path / "Zemax" / "BlackBoxes" / "Lens.ZBB"
    assert record["black_boxes"]["in_zemax"][0]["sha256"] == zemax_archive.sha256_of(installed)
    assert record["lens_file"] == LENS_FILE
    assert record["black_boxes"]["already_there"] == []


def test_a_box_that_zemax_had_before_the_archive_was_opened_is_told(tmp_path, capsys):
    """Zemax's archive tool leaves it as it is, so an older version of the lens could be traced."""
    archive = archive_file(tmp_path)
    zos, oss = stand_in_zemax(tmp_path)
    zos.version = "24"
    installed = tmp_path / "Zemax" / "BlackBoxes" / "Lens.ZBB"
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b"an older version")

    probe_blackbox.probe_lens(zos, oss, archive, tmp_path / "out")

    assert "already had a black box called Lens.ZBB" in capsys.readouterr().out
    assert installed.read_bytes() == b"an older version"


# ---- A loose download: lens file, black box and .ZDA, no archive ----


def loose_files(tmp_path: Path) -> Path:
    """A lens file with its box and .ZDA beside it; the lens file."""
    folder = tmp_path / "vendor"
    folder.mkdir()
    for name, content in (("Loose.zmx", b"lens"), ("Loose.ZBB", b"box"), ("Loose.ZDA", b"d")):
        (folder / name).write_bytes(content)
    return folder / "Loose.zmx"


def test_the_black_box_is_the_one_of_the_same_name_or_the_only_one(tmp_path):
    lens = loose_files(tmp_path)
    (lens.parent / "Other.ZBB").write_bytes(b"other")
    assert zemax_archive.black_box_beside(lens).name == "Loose.ZBB"
    (lens.parent / "Loose.ZBB").unlink()
    assert zemax_archive.black_box_beside(lens).name == "Other.ZBB"
    (lens.parent / "Another.zbb").write_bytes(b"another")
    with pytest.raises(ValueError, match="several .ZBB files.*--black-box"):
        zemax_archive.black_box_beside(lens)
    assert zemax_archive.black_box_beside(lens, lens.parent / "Other.ZBB").name == "Other.ZBB"
    for box in lens.parent.glob("*.[zZ][bB][bB]"):
        box.unlink()
    with pytest.raises(ValueError, match="no .ZBB file"):
        zemax_archive.black_box_beside(lens)


def test_a_file_that_is_not_zemaxs_is_refused():
    assert zemax_archive.is_archive(Path("x.ZAR"))
    assert not zemax_archive.is_archive(Path("x.zmx"))
    with pytest.raises(ValueError, match="not a Zemax file"):
        zemax_archive.is_archive(Path("x.step"))


def test_loose_files_are_copied_and_the_box_is_placed_and_recorded(tmp_path):
    lens = loose_files(tmp_path)
    zos, oss = stand_in_zemax(tmp_path)

    with zemax_archive.opened_lens_file(zos, oss, lens) as (source, record):
        assert source.name == "Loose.zmx" and source.read_bytes() == b"lens"
        assert source.parent != lens.parent  # Zemax writes beside it: never the maker's
        assert (source.parent / "Loose.ZDA").read_bytes() == b"d"
        assert oss.emptied == 0

    assert oss.emptied == 1
    assert lens.read_bytes() == b"lens"  # untouched
    installed = tmp_path / "Zemax" / "BlackBoxes" / "Loose.ZBB"
    assert installed.read_bytes() == b"box"
    assert record["black_boxes"]["placed"] == ["Loose.ZBB"]
    assert record["black_boxes"]["in_zemax"] == [
        {"name": "Loose.ZBB", "bytes": 3, "sha256": zemax_archive.sha256_of(installed)}
    ]
    assert set(record["loose_files"]) == {"zmx", "zbb", "zda"}
    assert record["loose_files"]["zmx"]["sha256"] == zemax_archive.sha256_of(lens)
    assert "zar" not in record


def test_a_different_box_of_the_same_name_in_zemax_stops_a_loose_run(tmp_path):
    lens = loose_files(tmp_path)
    zos, oss = stand_in_zemax(tmp_path)
    other = tmp_path / "Zemax" / "BlackBoxes" / "Loose.ZBB"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"another maker's box")

    with pytest.raises(RuntimeError, match="differs"):
        with zemax_archive.opened_lens_file(zos, oss, lens):
            raise AssertionError("must not be opened")
    assert other.read_bytes() == b"another maker's box"
    assert oss.emptied == 1

    other.write_bytes(b"box")  # the same box already there is kept, and recorded
    with zemax_archive.opened_lens_file(zos, oss, lens) as (_, record):
        assert record["black_boxes"]["placed"] == []
        assert record["black_boxes"]["in_zemax"][0]["bytes"] == 3
