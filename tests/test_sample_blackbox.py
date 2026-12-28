"""A whole sampling and fit, and its checks, against a stand-in for OpticStudio."""

from __future__ import annotations

import contextlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from stand_in import StandIn

from whitebox_maker import cli, fit_blackbox
from whitebox_maker import probe_blackbox as probing
from whitebox_maker import sample_blackbox as sampling
from whitebox_maker import sampling_plan as planning
from whitebox_maker.sampling_plan import Asked


def test_the_console_says_how_many_rays_were_traced_at_a_wavelength():
    entry = {"fit_rays_traced": 15322, "test_rays_traced": 3158}

    message = sampling.traced_message(0.405, entry, {"fit": 25_000, "test": 5_000})

    assert message.startswith("0.405 um: traced 15322 of 25000 fit rays (61 %) and 3158 of 5000")
    assert "63 %" in message and "outside the box's accepted rays" in message


class Surface:
    def __init__(self, semi_diameter: float = 0.0, stop: bool = False) -> None:
        self.TypeName, self.Comment, self.Radius, self.Thickness = "Standard", "", math.inf, 0.0
        self.Material, self.SemiDiameter, self.IsStop = "", semi_diameter, stop
        self.apertures = []
        self.SemiDiameterCell = SimpleNamespace(MakeSolveFixed=lambda: None)
        self.MechanicalSemiDiameter = semi_diameter
        self.MechanicalSemiDiameterCell = SimpleNamespace(MakeSolveFixed=lambda: None)
        settings = SimpleNamespace(_S_CircularAperture=SimpleNamespace(MaximumRadius=0.0))
        self.ApertureData = SimpleNamespace(
            CurrentType="CircularAperture",
            CurrentTypeSettings=settings,
            CreateApertureTypeSettings=lambda kind: SimpleNamespace(
                _S_CircularAperture=SimpleNamespace(MaximumRadius=0.0)
            ),
            ChangeApertureTypeSettings=lambda new: setattr(
                self.ApertureData, "CurrentTypeSettings", new
            ),
        )


def stand_in_probe(aperture_type: str, value: float):
    surfaces = [Surface(), Surface(10.0, stop=True), Surface()]
    fields = [SimpleNamespace(X=0.0, Y=y) for y in (0.0, 3.0, -3.0)]
    data = SimpleNamespace(
        Aperture=SimpleNamespace(ApertureType=aperture_type, ApertureValue=value),
        Fields=SimpleNamespace(NumberOfFields=3, GetField=lambda number: fields[number - 1]),
    )
    lde = SimpleNamespace(NumberOfSurfaces=3, GetSurfaceAt=lambda number: surfaces[number])
    oss = SimpleNamespace(LDE=lde, SystemData=data, update_status=lambda: None)
    zos = SimpleNamespace(
        ZOSAPI=SimpleNamespace(
            Editors=SimpleNamespace(
                LDE=SimpleNamespace(SurfaceApertureTypes=SimpleNamespace(CircularAperture="C"))
            )
        )
    )
    return SimpleNamespace(oss=oss, zos=zos), surfaces, fields


def test_a_float_by_stop_size_file_is_widened_at_the_stop():
    probe, surfaces, fields = stand_in_probe("FloatByStopSize", 10.0)
    settings = {"aperture_type": "FloatByStopSize"}
    sampling.widen(probe, settings, {"pupil_radius_mm": 13.0, "largest_field_deg": 8.5})
    assert surfaces[1].SemiDiameter == 13.0
    assert surfaces[1].MechanicalSemiDiameter == 13.0  # widened with it (it was 10 mm)
    assert surfaces[1].ApertureData.CurrentTypeSettings._S_CircularAperture.MaximumRadius == 13.0
    assert fields[-1].Y == 8.5 and probe.oss.SystemData.Aperture.ApertureValue == 10.0


def test_an_entrance_pupil_file_is_widened_by_its_diameter():
    probe, surfaces, fields = stand_in_probe("EntrancePupilDiameter", 4.0)
    settings = {"aperture_type": "EntrancePupilDiameter"}
    sampling.widen(probe, settings, {"pupil_radius_mm": 5.0, "largest_field_deg": 3.6})
    assert probe.oss.SystemData.Aperture.ApertureValue == 10.0 and fields[-1].Y == 3.6
    assert surfaces[1].SemiDiameter == 10.0  # the stop is left alone


def test_the_codes_of_the_blocked_rays_are_kept_apart():
    def trace(rays, surface, wave):
        errors = [0, 6, 0, 3] if surface > 1 else [0, 0, 0, 3]
        vignettes = [0, 0, 3, 0] if surface > 1 else [0] * 4
        numbers = dict.fromkeys(("x", "y", "z", "l", "m", "n", "opd"), 1.0)
        return [{**numbers, "error": e, "vignette": v} for e, v in zip(errors, vignettes)]

    sampled = sampling.trace_samples(SimpleNamespace(trace=trace), np.zeros((4, 4)), 3, 1)

    assert sampled["error"].tolist() == [0, 6, 0, 3]
    assert sampling.blocked_by_code(sampled) == {
        "error 6, vignetting 0": 1,
        "error 0, vignetting 3": 1,
        "error 3, vignetting 0": 1,
        "of these, not launched": 1,
    }


def write_run(folder: Path, text: str, samples: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "info.json").write_text(text)
    if samples:
        (folder / "samples.npz").write_text(text)


def test_earlier_samples_are_set_aside_by_a_run_that_worked_and_left_alone_by_one_that_failed(
    tmp_path,
):
    output = tmp_path / "Cousa"
    here = output / "infrared"
    write_run(here, "old")
    write_run(output / "visible", "other band")

    write_run(tmp_path / "failed", "failed", samples=False)
    sampling.keep_run(output, Path("infrared"), tmp_path / "failed", worked=False)
    assert (here / "samples.npz").read_text() == (here / "info.json").read_text() == "old"
    assert (here / "info_failed.json").read_text() == "failed"

    for text in ("new", "newer"):
        write_run(tmp_path / text, text)
        sampling.keep_run(output, Path("infrared"), tmp_path / text, worked=True)
        assert (here / "samples.npz").read_text() == text
    aside = output / "superseded"
    assert sorted(path.read_text() for path in aside.glob("infrared_*/samples.npz")) == [
        "new",
        "old",
    ]
    assert (output / "visible" / "samples.npz").read_text() == "other band"


def test_setting_earlier_samples_aside_leaves_the_probe_and_other_files(tmp_path):
    output = tmp_path / "lens"
    write_run(output, "old")
    (output / "probe.json").write_text("probe")
    write_run(tmp_path / "new", "new")

    sampling.keep_run(output, Path(), tmp_path / "new", worked=True)

    assert (output / "probe.json").read_text() == "probe"
    assert [path.read_text() for path in output.glob("superseded/run_*/samples.npz")] == ["old"]


def sample_stand_in(monkeypatch, output: Path, asked: Asked = Asked(), **options) -> bool:
    """Sample a made-up scan lens (its box is 10 mm of air with a rim) into ``output``."""
    opened = []

    def fresh(zos, oss) -> StandIn:
        return StandIn([680, 800], [0, 11.5], 4.0, rim=(47, 12.07))

    def reopened(probe, source) -> None:  # the file as the maker wrote it, each time
        opened.append(source)
        probe.__init__([680, 800], [0, 11.5], 4.0, rim=(47, 12.07))

    replacements = {
        "Probe": fresh,
        "opened_lens_file": lambda *a: contextlib.nullcontext(("box.zmx", {})),
        "load_lens_file": reopened,
    }
    for name, value in replacements.items():
        monkeypatch.setattr(sampling, name, value)
    monkeypatch.setattr(planning, "FIT_RAYS", 1000)
    monkeypatch.setattr(planning, "TEST_RAYS", 100)
    output.mkdir(exist_ok=True)
    zos = SimpleNamespace(version="24")
    return sampling.sample_lens(zos, None, Path("box.zar"), output, "My lens", asked, **options)


def test_a_whole_sampling_can_be_read_by_the_fit(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "lens"
    assert sample_stand_in(monkeypatch, folder)

    assert "Plan:" in capsys.readouterr().out
    info, data = fit_blackbox.load_samples(folder)
    assert info["name"] == "My lens" and info["archive"] == "box.zar"
    assert info["domain"] == {"pupil_radius_mm": 6.0, "largest_field_deg": 16.5}
    assert info["own_pupil_radius_mm"] == 2.0 and info["field_angles_deg"] == [0.0, 11.5]
    assert "you" in info["plan"]["reasons"]["wavelengths"]
    assert info["plan"]["passing"][0] == [0.0, 1.0]
    assert data["w1_fit_error"].shape == (info["plan"]["fit_rays"],)
    blocked = info["wavelengths"][0]["fit_rays_blocked_by_code"]
    assert blocked == {"error 6, vignetting 0": int((data["w1_fit_error"] == 6).sum())}
    # the skew field starts at the file's own pupil, and moves by its own angle in x: 5 mm to the
    # box, 10 through it and 5 behind it
    skew = info["plan"]["wide_fields_deg"][-1]
    moved = data["reference_wide_w2_f3_x"][0] - 2.0 * data["reference_pupil"][0, 0]
    assert moved == pytest.approx(20.0 * math.tan(math.radians(skew["x"])))


def test_the_plan_alone_samples_nothing(monkeypatch, tmp_path):
    assert sample_stand_in(monkeypatch, tmp_path, plan_only=True)
    assert [path.name for path in tmp_path.iterdir()] == ["plan.json"]
    written = json.loads((tmp_path / "plan.json").read_text())
    assert written["archive"] == "box.zar" and written["plan"]["beam_radius_mm"] == 6.0


def test_a_lens_that_cannot_be_planned_says_why_and_leaves_earlier_samples(
    monkeypatch, tmp_path, capsys
):
    write_run(tmp_path, "old")
    assert not sample_stand_in(monkeypatch, tmp_path, Asked(field_deg=2))
    assert "--field-deg 2 is less than the file's own" in capsys.readouterr().out
    assert (tmp_path / "samples.npz").read_text() == "old"
    assert "failed" in json.loads((tmp_path / "plan.json").read_text())


def test_a_run_that_fails_says_why_in_a_line_and_keeps_the_details(monkeypatch, tmp_path, capsys):
    def fails(*_arguments):
        raise RuntimeError("the licence was lost")

    monkeypatch.setattr(sampling, "sample_system", fails)
    assert not sample_stand_in(monkeypatch, tmp_path)
    said = capsys.readouterr().out
    assert "This run failed: the licence was lost" in said and "Traceback" not in said
    assert "Traceback" in json.loads((tmp_path / "info.json").read_text())["failed"]


def test_a_wide_range_is_sampled_in_runs_that_the_fit_merges(monkeypatch, tmp_path):
    write_run(tmp_path, "old")  # an earlier run in one piece must not be left beside the new ones
    assert sample_stand_in(monkeypatch, tmp_path, Asked(from_nm=400, to_nm=1300))

    folders = sorted(path.name for path in tmp_path.iterdir() if path.is_dir())
    assert folders == ["400-612nm", "612-1300nm", "superseded"]
    assert not (tmp_path / "samples.npz").exists()
    info, data = fit_blackbox.load_samples(tmp_path)
    waves = [entry["um"] for entry in info["wavelengths"]]
    assert waves == sorted(set(waves)) and waves.count(0.612) == 1
    assert [(band["low_um"], band["high_um"]) for band in info["bands"]] == [
        (0.4, 0.612),
        (0.612, 1.3),
    ]
    assert f"w{len(waves)}_fit_path_mm" in data and f"w{len(waves) + 1}_fit_path_mm" not in data

    # and the other way round: one run again
    assert sample_stand_in(monkeypatch, tmp_path)
    assert [entry["um"] for entry in fit_blackbox.load_samples(tmp_path)[0]["wavelengths"]][
        0
    ] == 0.68


def test_the_fit_command_makes_a_white_box_from_the_sampled_folder(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "lens"
    sample_stand_in(monkeypatch, folder)
    # the same ray on the box's surface and 10 mm further on gives the length of the box
    traces = {
        "2": [{"y": 1.0, "m": 0.6, "n": 0.8, "error": 0}],
        "3": [{"y": 8.5, "m": 0.6, "n": 0.8, "error": 0}],
    }
    probe = {
        "archive": "box.zar",
        "found": {"box surface": 2, "ray agreement": {"by_field_and_pupil": traces}},
    }
    (folder / "probe.json").write_text(json.dumps(probe))

    status = cli.main(["fit", str(folder), str(tmp_path / "fit.json"), "--transfer-order", "7"])

    printed = capsys.readouterr().out
    assert "FIT " in printed and status == (0 if "FIT PASS" in printed else 1)
    content = json.loads((tmp_path / "fit.json").read_text())
    assert content["geometry"] == {
        "lens_front_z_mm": 5.0,
        "output_plane_z_mm": pytest.approx(15.0),
        "image_z_mm": pytest.approx(20.0),
    }
    waves = [entry["um"] for entry in content["wavelengths"]]
    assert waves[0] == 0.68 and waves[-1] == 0.8 and len(waves) >= 12
    error = content["wavelengths"][0]["fit_error"]["sampled"]
    assert error["image_max_mm"] < 1e-3 and error["rays_compared"] > 20


def test_a_domain_zemax_does_not_launch_stops_the_sampling():
    domain = {"pupil_radius_mm": 13.0, "largest_field_deg": 5.5}
    tangent = math.tan(math.radians(5.5))

    def trace(rays, surface, wave, radius=13.0):
        out = []
        for hx, hy, px, py in rays:
            n = 1 / math.sqrt(1 + ((hx + hy) * tangent) ** 2)
            out.append(
                {"x": px * radius, "y": py * radius, "l": hx * tangent * n, "m": hy * tangent * n}
                | {"n": n}
            )
        return out

    sampling.check_domain(SimpleNamespace(trace=trace), domain)
    with pytest.raises(RuntimeError, match="launches x"):
        sampling.check_domain(SimpleNamespace(trace=lambda *a: trace(*a, radius=10.0)), domain)


def test_a_ray_zemax_does_not_trace_is_reported_with_its_codes_and_wavelength():
    domain = {"pupil_radius_mm": 13.0, "largest_field_deg": 5.5}
    tangent = math.tan(math.radians(5.5))

    def trace(rays, surface, wave):
        out = []
        for hx, hy, px, py in rays:
            if wave == 2 and hy == 1.0:
                out.append(
                    {"error": 2, "vignette": 0, "x": 0.0, "y": 0.0, "l": 0.0, "m": 0.0, "n": 0.0}
                )
                continue
            n = 1 / math.sqrt(1 + ((hx + hy) * tangent) ** 2)
            out.append(
                {
                    "error": 0,
                    "vignette": 0,
                    "x": px * 13.0,
                    "y": py * 13.0,
                    "l": hx * tangent * n,
                    "m": hy * tangent * n,
                    "n": n,
                }
            )
        return out

    sampling.check_domain(SimpleNamespace(trace=trace), domain)  # wavelength 1 only
    with pytest.raises(RuntimeError, match=r"wavelength 2, .*'error': 2"):
        sampling.check_domain(SimpleNamespace(trace=trace, status=lambda: ""), domain, waves=3)


def test_a_system_zemax_cannot_trace_is_reported_with_the_stage_and_status():
    def trace(rays, surface, wave):
        raise RuntimeError("Zemax's batch ray trace gave no result; system status: bad box")

    with pytest.raises(RuntimeError, match=r"after widening: .*bad box"):
        sampling.check_traceable(SimpleNamespace(trace=trace), "after widening")
    good = SimpleNamespace(trace=lambda *a: [{"n": 1.0}, {"n": 0.99}], status=lambda: "")
    sampling.check_traceable(good, "as loaded")
    empty = SimpleNamespace(
        trace=lambda *a: [{"n": 1.0}, {"error": 0, "n": 0.0}], status=lambda: ""
    )
    with pytest.raises(RuntimeError, match=r"as loaded: .*no direction.*'n': 0.0"):
        sampling.check_traceable(empty, "as loaded")


def test_a_stop_zemax_will_not_take_is_reported_with_its_status():
    probe, surfaces, fields = stand_in_probe("FloatByStopSize", 10.0)
    probe.oss.update_status = lambda: "Okay"
    sampling.set_stop_radius(probe.zos, probe, 13.0)
    probe.oss.update_status = lambda: "Invalid mechanical semi-diameter value 10 on surface 1!"
    with pytest.raises(RuntimeError, match="Invalid mechanical semi-diameter"):
        sampling.set_stop_radius(probe.zos, probe, 14.0)


# ---------------------------------------------- probing a lens


def test_probing_a_lens_loads_it_and_probes(monkeypatch, tmp_path):
    """ZOSPy's ``load`` returns None, which ``Probe.attempt`` reads as a failure: the probe then
    probed nothing and reported no failed step."""
    calls = []
    lde = SimpleNamespace(NumberOfSurfaces=8)
    oss = SimpleNamespace(LDE=lde, load=lambda path: calls.append(("load", path)))

    @contextlib.contextmanager
    def opened(*_arguments):
        yield tmp_path / "Lens.zmx", {"loose_files": {}}

    monkeypatch.setattr(probing, "opened_lens_file", opened)
    monkeypatch.setattr(probing, "probe_loaded", lambda probe, _scratch: calls.append("probed"))
    failures = probing.probe_lens(SimpleNamespace(), oss, tmp_path / "Lens.zmx", tmp_path / "out")
    assert failures == 0
    assert calls == [("load", tmp_path / "Lens.zmx"), "probed"]
    written = json.loads((tmp_path / "out" / "probe.json").read_text())
    assert written["archive"] == "Lens.zmx"


def test_a_lens_file_zemax_did_not_load_is_a_failure():
    probe = probing.Probe(None, SimpleNamespace(LDE=SimpleNamespace(NumberOfSurfaces=1)))
    probe.oss.load = lambda _path: None
    assert probe.attempt("load", lambda: probing.load_lens_file(probe, Path("x.zmx"))) is None
    assert "did not load" in probe.failed["load"]


def test_a_fit_names_as_refused_only_the_wavelengths_a_run_dropped():
    old_run = {
        "asked_shortest_um": 0.4,
        "used_shortest_um": 0.405,
        "refused_um": [0.4, 0.42, 0.44],
        "dropped_um": [0.4],
    }

    assert fit_blackbox.corrected_fall_back(old_run)["refused_um"] == [0.4]
