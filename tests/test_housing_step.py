"""Small made-up housings written as STEP files and read back."""

import os
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("OCP")

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from whitebox_maker import housing as H
from whitebox_maker.housing_step import HousingError

X = gp_Dir(1, 0, 0)


def rod(start, length, radius, direction=X):
    """A cylinder from ``start`` mm along the x axis."""
    corner = gp_Pnt(start * direction.X(), start * direction.Y(), start * direction.Z())
    return BRepPrimAPI_MakeCylinder(gp_Ax2(corner, direction), radius, length).Shape()


def lens_body():
    """A bored housing along x: a thread end of radius 10, then 15, then a chamfer to 13."""
    body = BRepAlgoAPI_Fuse(rod(0, 5, 10), rod(5, 23, 15)).Shape()
    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(28, 0, 0), X), 15, 13, 2).Shape()
    body = BRepAlgoAPI_Fuse(body, cone).Shape()
    return BRepAlgoAPI_Cut(body, rod(-1, 40, 8)).Shape()


def write_step(shape, path, unit="MM"):
    writer = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    try:
        writer.Transfer(shape, STEPControl_AsIs)
        writer.Write(str(path))
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")
    return path


def check_outline(housing):
    assert housing.length_mm == pytest.approx(30, abs=0.1)
    found = housing.radius_at(np.array([2, 10, 27, 29]))
    if found[0] > found[-1]:  # which end comes first means nothing
        found = housing.reversed().radius_at(np.array([2, 10, 27, 29]))
    assert found == pytest.approx([10, 15, 15, 14], abs=0.1)


@pytest.mark.parametrize("unit, name", [("MM", "mm"), ("INCH", "inch")])
def test_outline_of_a_body_along_x(tmp_path, unit, name):
    housing, profile, notes = H.from_step(write_step(lens_body(), tmp_path / "a.step", unit))
    check_outline(housing)
    assert profile.unit == name
    assert len(housing.sections) == 3
    assert any("No thread or knurl" in note for note in notes)


def test_holes_flats_and_a_screw_do_not_show(tmp_path):
    body = lens_body()
    hole = rod(0, 30, 1.5, gp_Dir(0, 1, 0))
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(15, 0, 0))
    body = BRepAlgoAPI_Cut(body, BRepBuilderAPI_Transform(hole, move).Shape()).Shape()
    flat = BRepPrimAPI_MakeBox(gp_Pnt(8, -20, 14), gp_Pnt(22, 20, 20)).Shape()
    body = BRepAlgoAPI_Cut(body, flat).Shape()
    screw = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(25, 0, 14), gp_Dir(0, 0, 1)), 1.5, 3).Shape()
    body = BRepAlgoAPI_Fuse(body, screw).Shape()
    housing, _, notes = H.from_step(write_step(body, tmp_path / "a.step"))
    check_outline(housing)
    assert any("sticks out" in note for note in notes)


def test_assembly_with_a_turned_and_moved_part_and_a_red_ring(tmp_path):
    """Two parts, each made at the origin and placed by the assembly, pointing askew."""
    document = TDocStd_Document(TCollection_ExtendedString("made up"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colours = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    assembly = shapes.NewShape()
    askew = gp_Trsf()
    askew.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 2, 3)), 0.7)
    moved = gp_Trsf()
    moved.SetTranslation(gp_Vec(40, -25, 60))
    place = moved.Multiplied(askew)
    for start, length, rgb in ((0, 20, (0.75, 0.75, 0.75)), (20, 6, (0.8, 0.0, 0.0))):
        part = shapes.AddShape(rod(0, length, 12), False)
        colour = Quantity_Color(*rgb, Quantity_TOC_sRGB)
        colours.SetColor(part, colour, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
        along = gp_Trsf()
        along.SetTranslation(gp_Vec(start, 0, 0))
        shapes.AddComponent(assembly, part, TopLoc_Location(place.Multiplied(along)))
    shapes.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.Transfer(document, STEPControl_AsIs)
    writer.Write(str(tmp_path / "a.step"))

    housing, _, _ = H.from_step(tmp_path / "a.step")
    assert housing.length_mm == pytest.approx(26, abs=0.1)
    assert housing.widest_diameter_mm == pytest.approx(24, abs=0.1)
    assert housing.colour == "silver"
    ring = [s for s in housing.sections if s.band]
    assert len(ring) == 1
    assert ring[0].end_mm - ring[0].start_mm == pytest.approx(6, abs=0.1)


def test_a_straight_knurl_is_marked(tmp_path):
    body = rod(0, 20, 20)
    for number in range(60):
        turn = gp_Trsf()
        turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), X), 2 * np.pi * number / 60)
        notch = BRepPrimAPI_MakeBox(gp_Pnt(12, -0.5, 19.5), gp_Pnt(21, 0.5, 21)).Shape()
        body = BRepAlgoAPI_Cut(body, BRepBuilderAPI_Transform(notch, turn).Shape()).Shape()
    housing, _, _ = H.from_step(write_step(body, tmp_path / "a.step"))
    assert sorted(s.marking for s in housing.sections) == ["", "knurl"]


def test_preview_and_main(tmp_path, capsys):
    step = write_step(lens_body(), tmp_path / "a.step")
    out, picture = tmp_path / "a.json", tmp_path / "a.png"
    pytest.importorskip("matplotlib")
    assert H.main([str(step), "--output", str(out), "--preview", str(picture)]) == 0
    assert picture.stat().st_size > 1000
    check_outline(H.from_json(out.read_text()))
    assert "--reversed" in capsys.readouterr().out


def test_an_outline_that_was_edited_is_not_written_over(tmp_path, capsys, monkeypatch):
    """The README asks for such edits ("marking": "knurl"); a second run once lost them."""
    monkeypatch.chdir(tmp_path)
    step = write_step(lens_body(), tmp_path / "a.step")
    outline = tmp_path / "a.housing.json"
    assert H.main([str(step)]) == 0
    assert H.main([str(step), "--reversed"]) == 0  # turning it round is no edit
    assert H.main([str(step)]) == 0

    edited = outline.read_text().replace('"marking": ""', '"marking": "knurl"', 1)
    outline.write_text(edited)
    assert H.main([str(step)]) == 1 and "left as it is" in capsys.readouterr().err
    assert outline.read_text() == edited


def test_no_solid_is_refused(tmp_path):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    line = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0), gp_Pnt(10, 0, 0)).Edge()
    with pytest.raises(HousingError, match="no solid"):
        H.from_step(write_step(line, tmp_path / "a.step"))


def test_nothing_round_is_refused(tmp_path):
    box = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
    with pytest.raises(HousingError, match="No axis of revolution"):
        H.from_step(write_step(box, tmp_path / "a.step"))


REAL_FILES = os.environ.get("WHITEBOX_MAKER_REAL_FILES")


@pytest.mark.skipif(not REAL_FILES, reason="WHITEBOX_MAKER_REAL_FILES does not name a folder")
def test_real_files_give_a_handful_of_sections():
    """Every STEP file in the folder (and below it) gives an outline that passes the checks."""
    files = [p for p in Path(REAL_FILES).rglob("*") if p.suffix.lower() in (".step", ".stp")]
    assert files
    for path in files:
        housing, profile, _ = H.from_step(path)
        assert H.from_json(housing.to_json()) == housing, path.name
        assert len(housing.sections) < 30, path.name
        assert housing.length_mm == pytest.approx(profile.length_mm, abs=0.01)
