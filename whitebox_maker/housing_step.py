"""Read the outer outline of a lens housing from a STEP file.

Why the OpenCascade kernel (the ``step`` extra) and not the STEP text: makers' files come in
inches as well as millimetres, as assemblies whose parts are placed by transforms, as solids or
as loose surfaces (no "solid" at all), and partly as splines. The kernel handles all of these;
reading the text for circles and cylinders would have to redo each, and would fail quietly on
the file that does something new. The price is an optional download of about 60 MB.

The outline is measured, not read from the list of faces: the body is turned into small
triangles, cut square to the axis every ``STATION_MM``, and at each cut the radius that the
body reaches over at least a tenth of the way round is kept. So bores, screw holes, flats and
engraving do not show, and neither does a screw or a dot that sticks out.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

STATION_MM = 0.05  # spacing of the cuts along the axis
MESH_MM = 0.02  # how far a triangle may lie from the true surface
MESH_ANGLE_RAD = 0.1
AZIMUTHS = 1440  # directions round the axis: fine enough to see the teeth of a knurl
OUTER_PERCENTILE = 90.0  # what reaches out over less than the rest of the circle is left out
MERIDIANS = 8  # directions in which the outline is followed along the axis, to find threads
CHUNK = 200_000  # (triangle, cut) pairs handled at once, to stay small in memory
ROUND_FACE_SHARE = 0.05  # the axis must carry at least this share of the body's surface


class HousingError(Exception):
    """Why a housing could not be made, in words for the person who gave the file."""


@dataclass
class Mesh:
    """The body as triangles, in mm, with the axis along z.

    Attributes
    ----------
    triangles : numpy.ndarray
        Corners, shape (triangles, 3, 3).
    colours : numpy.ndarray
        For each triangle, its place in ``palette``.
    palette : list of tuple or None
        The colours of the file as (red, green, blue) from 0 to 1; None is "no colour given".
    """

    triangles: np.ndarray
    colours: np.ndarray
    palette: list


@dataclass
class Profile:
    """The outer radius along the axis.

    Attributes
    ----------
    z_mm : numpy.ndarray
        Middle of each cut, from 0 at end A.
    radius_mm : numpy.ndarray
        Outer radius there.
    reach_mm : numpy.ndarray
        The furthest anything reaches there, in any direction.
    colours : numpy.ndarray
        Colour (place in ``palette``) of most of the outer surface there.
    teeth : numpy.ndarray
        How many teeth are counted round the circle there.
    meridians_mm : numpy.ndarray
        The radius along a few single directions, shape (cuts, ``MERIDIANS``).
    length_mm : float
        From end A to end B.
    """

    z_mm: np.ndarray
    radius_mm: np.ndarray
    reach_mm: np.ndarray
    colours: np.ndarray
    teeth: np.ndarray
    meridians_mm: np.ndarray
    palette: list
    length_mm: float
    mesh: Mesh
    unit: str


def file_unit(path: Path) -> str:
    """The length unit the file is written in, as far as its text says ("mm", "inch", ...)."""
    text = path.read_bytes().upper()
    if b"CONVERSION_BASED_UNIT" in text and b"'INCH'" in text:
        return "inch"
    for prefix, unit in ((b".MILLI.", "mm"), (b".CENTI.", "cm"), (b".MICRO.", "um")):
        if prefix + b",.METRE." in text.replace(b" ", b""):
            return unit
    return "m" if b"$,.METRE." in text.replace(b" ", b"") else "not stated"


def read_profile(path: str | Path) -> Profile:
    """The outer outline of the revolved body in a STEP file.

    Parameters
    ----------
    path : str or pathlib.Path
        The maker's STEP file.

    Returns
    -------
    Profile
        Radius against position, in mm whatever the file's unit, with end A at 0.

    Raises
    ------
    HousingError
        If the file is not a STEP file, holds no body, or has no axis of revolution.
    """
    path = Path(path)
    if not path.is_file():
        raise HousingError(f"There is no file {path}. Check the name and try again.")
    with path.open("rb") as handle:
        if not handle.read(200).lstrip().startswith(b"ISO-10303-21"):
            raise HousingError(
                f"{path.name} is not a STEP file. Download the STEP file (.step or .stp) of "
                "the lens from its maker."
            )
    faces = _load(path)
    origin, direction = _axis(faces, path.name)
    mesh = _mesh(faces, origin, direction)
    return _cut(mesh, file_unit(path))


def _load(path: Path) -> list[tuple]:
    """Every face of the file where the assembly puts it (in mm), each with its colour."""
    try:
        from OCP.collections import Sequence_TDF_Label
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.Message import Message, Message_Gravity
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        from OCP.TCollection import TCollection_ExtendedString
        from OCP.TDocStd import TDocStd_Document
        from OCP.TopLoc import TopLoc_Location
        from OCP.XCAFDoc import XCAFDoc_DocumentTool
    except ImportError as error:
        raise HousingError(
            "Reading a STEP file needs an extra download. Install it with: "
            'pip install "whitebox-maker[step]"'
        ) from error

    for printer in Message.DefaultMessenger_s().Printers():  # keep the kernel quiet
        printer.SetTraceLevel(Message_Gravity.Message_Fail)
    document = TDocStd_Document(TCollection_ExtendedString("housing"))
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise HousingError(
            f"{path.name} could not be read as a STEP file. It may be cut short: download it again."
        )
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colour_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    roots = Sequence_TDF_Label()
    shape_tool.GetFreeShapes(roots)
    faces: list[tuple] = []
    for number in range(1, roots.Length() + 1):
        _walk(roots.Value(number), TopLoc_Location(), None, colour_tool, faces)
    if not faces:
        raise HousingError(
            f"{path.name} holds no solid body or surfaces, so there is no outline to read. "
            "Ask the maker for the 3D model of the lens."
        )
    return faces


def _walk(label, location, colour, colour_tool, faces: list[tuple]) -> None:
    """Add to ``faces`` those of a part, or of every part of an assembly, moved into place.

    A colour may be given to a face, to the solid that holds it, to the part or to one use of
    the part in an assembly; the closest to the face wins.
    """
    from OCP.collections import Sequence_TDF_Label
    from OCP.TDF import TDF_Label
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.XCAFDoc import XCAFDoc_ShapeTool

    colour = _colour(colour_tool, label) or colour
    if XCAFDoc_ShapeTool.IsAssembly_s(label):
        components = Sequence_TDF_Label()
        XCAFDoc_ShapeTool.GetComponents_s(label, components)
        for number in range(1, components.Length() + 1):
            component = components.Value(number)
            part = TDF_Label()
            XCAFDoc_ShapeTool.GetReferredShape_s(component, part)
            placed = location.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(component))
            used_as = _colour(colour_tool, component) or colour
            _walk(part, placed, used_as, colour_tool, faces)
        return

    shape = XCAFDoc_ShapeTool.GetShape_s(label)
    # The faces of each solid, then those that belong to no solid (a body made of surfaces).
    groups = []
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        solid = solids.Current()
        own = _colour(colour_tool, solid) or colour
        groups.append((TopExp_Explorer(solid, TopAbs_FACE), own))
        solids.Next()
    groups.append((TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SOLID), colour))
    for explorer, group_colour in groups:
        while explorer.More():
            face = explorer.Current()
            moved = TopoDS.Face(face.Moved(location))
            faces.append((moved, _colour(colour_tool, face) or group_colour))
            explorer.Next()


def _colour(colour_tool, labelled) -> tuple | None:
    """The colour of a shape or of a label of the document, or None."""
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    from OCP.TDF import TDF_Label
    from OCP.XCAFDoc import XCAFDoc_ColorType

    colour = Quantity_Color()
    ask = colour_tool.GetColor_s if isinstance(labelled, TDF_Label) else colour_tool.GetColor
    for kind in (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen):
        if ask(labelled, kind, colour):
            return tuple(round(value, 2) for value in colour.Values(Quantity_TOC_sRGB))
    return None


def _axis(faces: list[tuple], name: str) -> tuple[np.ndarray, np.ndarray]:
    """A point on, and the direction of, the axis that carries the most turned surface."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_SurfaceType as Kind
    from OCP.GProp import GProp_GProps

    turned = {
        Kind.GeomAbs_Cylinder: lambda surface: surface.Cylinder().Axis(),
        Kind.GeomAbs_Cone: lambda surface: surface.Cone().Axis(),
        Kind.GeomAbs_Torus: lambda surface: surface.Torus().Axis(),
        Kind.GeomAbs_SurfaceOfRevolution: lambda surface: surface.AxeOfRevolution(),
    }
    lines: list[list] = []  # [point, direction, area]
    total_area = 0.0
    for face, _ in faces:
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, properties)
        area = abs(properties.Mass())
        total_area += area
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() not in turned:
            continue
        axis = turned[surface.GetType()](surface)
        direction = np.array(axis.Direction().Coord())
        direction *= np.sign(direction[np.argmax(np.abs(direction))])
        point = np.array(axis.Location().Coord())
        for line in lines:
            off_line = np.cross(point - line[0], line[1])
            if abs(direction @ line[1]) > 1 - 1e-6 and np.linalg.norm(off_line) < 0.05:
                line[2] += area
                break
        else:
            lines.append([point, direction, area])

    if not lines or max(line[2] for line in lines) < ROUND_FACE_SHARE * total_area:
        raise HousingError(
            f"No axis of revolution was found in {name}: hardly anything in it is round about "
            "one line. Is it the lens itself? Otherwise type the outline by hand."
        )
    point, direction, _ = max(lines, key=lambda line: line[2])
    return point - direction * (point @ direction), direction


def _mesh(faces: list[tuple], origin: np.ndarray, direction: np.ndarray) -> Mesh:
    """The body as triangles in the axis's own frame (the axis is z)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Builder, TopoDS_Compound

    body = TopoDS_Compound()
    builder = TopoDS_Builder()
    builder.MakeCompound(body)
    for face, _ in faces:
        builder.Add(body, face)
    BRepMesh_IncrementalMesh(body, MESH_MM, False, MESH_ANGLE_RAD, True)
    helper = np.eye(3)[np.argmin(np.abs(direction))]
    across = np.cross(helper, direction)
    across /= np.linalg.norm(across)
    frame = np.array([across, np.cross(direction, across), direction])

    triangles, colours, palette = [], [], []
    for face, colour in faces:
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is None:
            continue
        transform = location.Transformation()
        nodes = np.array(
            [
                triangulation.Node(number).Transformed(transform).Coord()
                for number in range(1, triangulation.NbNodes() + 1)
            ]
        )
        corners = np.array(
            [
                triangulation.Triangle(number).Get()
                for number in range(1, triangulation.NbTriangles() + 1)
            ]
        )
        if colour not in palette:
            palette.append(colour)
        triangles.append(((nodes - origin) @ frame.T)[corners - 1])
        colours.append(np.full(len(corners), palette.index(colour)))
    return Mesh(np.concatenate(triangles), np.concatenate(colours), palette)


def _cut(mesh: Mesh, unit: str) -> Profile:
    """Cut the triangles square to the axis and keep the outer radius at each cut."""
    z = mesh.triangles[:, :, 2]
    start = z.min()
    mesh.triangles[:, :, 2] -= start
    length = float(z.max())
    count = max(1, int(round(length / STATION_MM)))
    step = length / count
    stations = (np.arange(count) + 0.5) * step

    # Which cuts each triangle meets.
    first = np.searchsorted(stations, z.min(axis=1))
    last = np.searchsorted(stations, z.max(axis=1))
    meets = np.maximum(last - first, 0)
    radius = np.zeros((count, AZIMUTHS), dtype=np.float32)
    colour = np.zeros((count, AZIMUTHS), dtype=np.int16)

    used = np.flatnonzero(meets)
    running = np.cumsum(meets[used])
    borders = np.searchsorted(running, np.arange(CHUNK, running[-1], CHUNK))
    for chunk in np.split(used, borders):
        if not len(chunk):
            continue
        triangle = np.repeat(chunk, meets[chunk])
        offset = np.arange(len(triangle)) - np.repeat(
            np.cumsum(meets[chunk]) - meets[chunk], meets[chunk]
        )
        station = first[triangle] + offset
        _add_cuts(mesh, triangle, station, stations, radius, colour)

    outer = np.percentile(radius, OUTER_PERCENTILE, axis=1, method="nearest")
    at_outer = np.abs(radius - outer[:, None]) < 0.1
    votes = np.stack(
        [((colour == number) & at_outer).sum(axis=1) for number in range(len(mesh.palette))]
    )
    return Profile(
        stations,
        outer.astype(float),
        radius.max(axis=1).astype(float),
        votes.argmax(axis=0),
        _count_teeth(radius, outer),
        radius[:, :: AZIMUTHS // MERIDIANS].astype(float),
        mesh.palette,
        length,
        mesh,
        unit,
    )


def cross_section(mesh: Mesh) -> np.ndarray:
    """Where the plane x = 0, which holds the axis, cuts the body.

    Returns
    -------
    numpy.ndarray
        Line pieces as (z, y) in mm, shape (pieces, 2, 2).
    """
    corners = mesh.triangles
    side = corners[:, :, 0] > 1e-7  # just off zero, so corners lying in the plane count once
    corners = corners[side.any(axis=1) & ~side.all(axis=1)]
    ends = _crossings(corners, corners[:, :, 0] - 1e-7)
    return ends[:, :, [2, 1]]


def _crossings(corners: np.ndarray, height: np.ndarray) -> np.ndarray:
    """The two points where each triangle crosses zero ``height`` (every triangle must)."""
    above = height > 0
    ends = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        crosses = above[:, a] != above[:, b]
        with np.errstate(divide="ignore", invalid="ignore"):
            share = height[:, a] / (height[:, a] - height[:, b])
            point = corners[:, a] + share[:, None] * (corners[:, b] - corners[:, a])
        ends.append(np.where(crosses[:, None], point, np.nan))
    ends = np.stack(ends, axis=1)  # two of the three are points, one is empty
    order = np.argsort(np.isnan(ends[:, :, 0]), axis=1, kind="stable")[:, :2]
    return np.take_along_axis(ends, order[:, :, None], axis=1)


def _add_cuts(mesh, triangle, station, stations, radius, colour) -> None:
    """Add to ``radius`` the segment in which each cut crosses each triangle."""
    corners = mesh.triangles[triangle]
    height = corners[:, :, 2] - stations[station][:, None]
    above = height > 0
    crossed = above.any(axis=1) & ~above.all(axis=1)
    ends = _crossings(corners[crossed], height[crossed])[:, :, :2]
    station, triangle = station[crossed], triangle[crossed]

    # Enough points along each segment to leave no direction it spans without one.
    length = np.hypot(*(ends[:, 1] - ends[:, 0]).T)
    nearest = np.minimum(*np.hypot(ends[:, :, 0], ends[:, :, 1]).T)
    spanned = np.minimum(length / np.maximum(nearest, 1e-3), np.pi) / (2 * np.pi) * AZIMUTHS
    flat_radius, flat_colour = radius.reshape(-1), colour.reshape(-1)
    fewest = 0
    for most in (8, 32, 128, AZIMUTHS):
        these = (spanned < most) & (spanned >= fewest)
        fewest = most
        if not these.any():
            continue
        share = np.linspace(0.0, 1.0, int(most * 1.5) + 2)[None, :, None]
        points = ends[these, :1] + share * (ends[these, 1:] - ends[these, :1])
        point_radius = np.hypot(points[:, :, 0], points[:, :, 1]).ravel().astype(np.float32)
        turn = np.arctan2(points[:, :, 1], points[:, :, 0]) / (2 * np.pi)
        azimuth = np.floor(turn * AZIMUTHS).astype(int).ravel() % AZIMUTHS
        place = np.repeat(station[these], share.shape[1]) * AZIMUTHS + azimuth
        np.maximum.at(flat_radius, place, point_radius)
        winners = point_radius >= flat_radius[place]
        flat_colour[place[winners]] = np.repeat(mesh.colours[triangle[these]], share.shape[1])[
            winners
        ]


def _count_teeth(radius: np.ndarray, outer: np.ndarray) -> np.ndarray:
    """How many teeth a straight knurl has at each cut: the fewest found in any quarter, times 4.

    Counting by quarters leaves out engraving, which only goes part of the way round.
    """
    low = radius < (outer - 0.15)[:, None]
    low &= radius > (outer - 1.5)[:, None]  # deeper than that is a hole or a slot, not a tooth
    starts = low & ~np.roll(low, 1, axis=1)
    quarters = starts.reshape(len(outer), 4, -1).sum(axis=2)
    return 4 * quarters.min(axis=1)
