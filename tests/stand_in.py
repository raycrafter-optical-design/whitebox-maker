"""A stand-in for OpticStudio with a made-up lens loaded, for the tests.

Its "black box" is a stretch of air with one round rim, so where every ray goes is known. The parts
of the ZOS-API that ``prepare_box``, ``working_wavelengths`` and ``sample_blackbox`` use are
imitated: surfaces, fields, wavelengths, aperture and configurations can be read and set.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

BOX_LENGTH_MM = 10.0


class Row:
    """A surface of the Lens Data Editor."""

    def __init__(self, kind: str, thickness: float, material: str = "", radius: float = 0.0):
        self.TypeName, self.Comment, self.Radius = kind, "", math.inf
        self.Thickness, self.Material, self.IsStop = thickness, material, False
        self.SemiDiameter = self.MechanicalSemiDiameter = radius
        fixed = SimpleNamespace(MakeSolveFixed=lambda: None)
        self.ThicknessCell = self.MaterialCell = fixed
        self.SemiDiameterCell = self.MechanicalSemiDiameterCell = fixed
        self.ApertureData = SimpleNamespace(
            CurrentType="CircularAperture",
            CurrentTypeSettings=None,
            CreateApertureTypeSettings=lambda _kind: SimpleNamespace(
                _S_CircularAperture=SimpleNamespace(MaximumRadius=0.0)
            ),
            ChangeApertureTypeSettings=self.change_aperture,
        )

    def change_aperture(self, settings: Any) -> None:
        self.ApertureData.CurrentTypeSettings = settings


class Listed:
    """Fields or wavelengths: a list with the ZOS-API's names for its length and its members."""

    def __init__(self, members: list[Any], what: str) -> None:
        self.members, self.what = members, what

    def __getattr__(self, name: str) -> Any:
        if name == f"NumberOf{self.what}s":
            return len(self.members)
        if name == f"Get{self.what}":
            return lambda number: self.members[number - 1]
        raise AttributeError(name)


class StandIn:
    """OpticStudio with a lens loaded; it takes the place of ``probe_blackbox.Probe``.

    Parameters
    ----------
    wavelengths_nm, fields, beam_mm
        The file's own. ``fields`` are along y: degrees, or with ``focal_length_mm`` heights in mm.
    rim : tuple of float
        How far behind the stop the rim is that stops light, and its radius, mm.
    works_nm : tuple of float
        The black box gives an error at every wavelength while one that is set is outside this.
    mirror_angles_deg : sequence of float
        With these the file has scan mirrors between stop and box, and one configuration for each
        angle at which they send the light into the box. It is saved in the last.
    behind : sequence of (thickness, material)
        Surfaces behind the working distance; "WATER" lacks wavelengths beyond 1100 nm.
    """

    def __init__(
        self,
        wavelengths_nm: Sequence[float],
        fields: Sequence[float],
        beam_mm: float,
        rim: tuple[float, float],
        works_nm: tuple[float, float] = (200.0, 5000.0),
        focal_length_mm: float | None = None,
        aperture_type: str = "EntrancePupilDiameter",
        mirror_angles_deg: Sequence[float] = (),
        behind: Sequence[tuple[float, str]] = (),
        object_mm: float = math.inf,
    ) -> None:
        self.rim, self.works_nm, self.focal_length_mm = rim, works_nm, focal_length_mm
        self.angles = list(mirror_angles_deg)
        self.current = len(self.angles)
        self.true_beam_mm = beam_mm
        stop = Row("Standard", 5.0, radius=beam_mm / 2)
        stop.IsStop = True
        mirrors = [
            Row("Coordinate Break", 0.0, "-"),
            Row("Standard", 0.0, "MIRROR"),
            Row("Coordinate Break", -20.0, "-"),
        ]
        self.rows = [
            Row("Standard", object_mm),
            *([Row("Standard", 0.0)] if self.angles else []),
            stop,
            *(mirrors if self.angles else []),
            Row("Black Box Lens", 0.0),
            Row("Standard", 5.0),
            *(Row("Standard", thickness, material) for thickness, material in behind),
            Row("Standard", 0.0),
        ]
        self.field_kind = "RealImageHeight" if focal_length_mm else "Angle"
        self.fields = Listed([SimpleNamespace(X=0.0, Y=y) for y in fields], "Field")
        self.fields.GetFieldType = lambda: self.field_kind
        self.fields.SetFieldType = self.set_field_type
        self.fields.AddField = lambda x, y, weight: self.fields.members.append(
            SimpleNamespace(X=x, Y=y)
        )
        self.waves = Listed(
            [
                SimpleNamespace(Wavelength=nm / 1000, IsPrimary=n == len(wavelengths_nm) // 2)
                for n, nm in enumerate(wavelengths_nm)
            ],
            "Wavelength",
        )
        self.waves.AddWavelength = lambda um, weight: self.waves.members.append(
            SimpleNamespace(Wavelength=um, IsPrimary=False)
        )
        self.waves.RemoveWavelength = lambda number: self.waves.members.pop(number - 1)
        value = beam_mm / 2 if aperture_type == "FloatByStopSize" else beam_mm
        self.aperture = SimpleNamespace(
            ApertureType=aperture_type,
            ApertureValue=8.0 if aperture_type == "ImageSpaceFNum" else value,
            AFocalImageSpace=False,
        )
        self.oss = SimpleNamespace(
            LDE=self,
            MCE=self,
            SystemData=SimpleNamespace(
                Aperture=self.aperture,
                Fields=self.fields,
                Wavelengths=self.waves,
                RayAiming=SimpleNamespace(RayAiming="Off"),
            ),
            update_status=lambda: "Okay",
        )
        system_data = SimpleNamespace(
            FieldType=SimpleNamespace(Angle="Angle"),
            ZemaxApertureType=SimpleNamespace(EntrancePupilDiameter="EntrancePupilDiameter"),
        )
        kinds = SimpleNamespace(CircularAperture="C")
        self.zos = SimpleNamespace(
            version="24",
            ZOSAPI=SimpleNamespace(
                SystemData=system_data,
                Editors=SimpleNamespace(LDE=SimpleNamespace(SurfaceApertureTypes=kinds)),
            ),
        )

    # ---- the Lens Data Editor and the Multi-Configuration Editor

    @property
    def NumberOfSurfaces(self) -> int:
        return len(self.rows)

    def GetSurfaceAt(self, number: int) -> Row:
        return self.rows[number]

    def RemoveSurfaceAt(self, number: int) -> None:
        del self.rows[number]

    @property
    def NumberOfConfigurations(self) -> int:
        return max(1, len(self.angles))

    def SetCurrentConfiguration(self, number: int) -> None:
        self.current = number

    def DeleteConfiguration(self, number: int) -> None:
        del self.angles[number - 1]
        self.current -= number < self.current

    # ---- what a ``Probe`` does

    def set_field_type(self, kind: str) -> None:
        self.field_kind = kind

    def status(self) -> str:
        return "Okay"

    @property
    def stop(self) -> int:
        return next(n for n, row in enumerate(self.rows) if row.IsStop)

    @property
    def box(self) -> int:
        return next(n for n, row in enumerate(self.rows) if "Black" in row.TypeName)

    def beam_radius_mm(self) -> float:
        if self.aperture.ApertureType == "FloatByStopSize":
            return self.rows[self.stop].SemiDiameter
        if self.aperture.ApertureType == "ImageSpaceFNum":
            return self.true_beam_mm / 2
        return self.aperture.ApertureValue / 2

    def refuses(self) -> bool:
        """Whether a wavelength that is set is outside what the box or a glass behind it takes."""
        set_nm = [1000 * wave.Wavelength for wave in self.waves.members]
        low, high = self.works_nm
        if any(row.Material == "WATER" for row in self.rows):
            high = min(high, 1100.0)
        return any(not low - 1e-6 <= nm <= high + 1e-6 for nm in set_nm)

    def launched(self, ray: tuple[float, ...]) -> tuple[float, ...]:
        """x, y, l, m, n at the stop of a ray given by field and pupil."""
        hx, hy, px, py = ray
        largest = max(math.hypot(f.X, f.Y) for f in self.fields.members)
        if self.field_kind == "Angle":
            tx, ty = (math.tan(math.radians(h * largest)) for h in (hx, hy))
        else:
            tx, ty = (h * largest / self.focal_length_mm for h in (hx, hy))
        n = 1 / math.sqrt(1 + tx * tx + ty * ty)
        radius = self.beam_radius_mm()
        return px * radius, py * radius, tx * n, ty * n, n

    def trace(
        self, rays: Sequence[tuple], surface: int, wave: int, from_surface: int | None = None
    ) -> list[dict[str, Any]]:
        assert 1 <= wave <= len(self.waves.members)
        refused = surface > self.box - 1 and self.refuses()
        turned = math.radians(self.angles[self.current - 1]) if self.angles else 0.0
        to_box_mm = sum(abs(self.rows[n].Thickness) for n in range(self.stop, self.box))
        behind_box_mm = sum(self.rows[n].Thickness for n in range(self.box + 1, surface))
        length_mm = to_box_mm + BOX_LENGTH_MM + behind_box_mm if surface > self.box else 0.0
        results = []
        for ray in rays:
            if from_surface is None:
                x, y, l_, m, n = self.launched(ray)
            else:
                x, y, _z, l_, m, n = ray
            if turned and surface > self.stop:  # only the angle matters: it is read, not sampled
                l_, n = l_ + math.sin(turned), -math.cos(turned)
            distance_mm, radius_mm = self.rim
            at_rim = math.hypot(x + distance_mm * l_ / n, y + distance_mm * m / n)
            stopped = surface > self.box and at_rim > radius_mm
            at = {"x": x + length_mm * l_ / n, "y": y + length_mm * m / n, "z": 0.0}
            result = at | {"l": l_, "m": m, "n": n, "opd": length_mm / n, "vignette": 0}
            results.append(result | {"error": 6 if stopped or refused else 0})
        return results

    def operand(self, name: str, int1: int = 0, int2: int = 0, *data: float) -> float:
        if name == "EPDI":
            return 2 * self.beam_radius_mm()
        if name != "OPTH":
            return 0.0
        start, end = self.trace([data], self.stop, 1)[0], self.trace([data], int1, 1)[0]
        return end["opd"] + start["l"] * start["x"] + start["m"] * start["y"]
