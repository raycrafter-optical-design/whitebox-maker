"""A black box surrogate over the visible as well as the infrared: its dispersion basis, bands,
and the merging of the band runs (evaluation#26, raycrafter#299)."""

import json

import numpy as np
import pytest

from whitebox_maker import fit_blackbox, surrogate_file
from whitebox_maker.ray_transfer import Clipping, Invariants, RayTransfer
from whitebox_maker.sampling_plan import Asked, wavelength_bands
from whitebox_maker.surrogate_file import (
    INTERPOLATION_FEWEST,
    INTERPOLATION_POWERS,
    INTERPOLATION_POWERS_WIDE,
    Band,
)

# Sellmeier coefficients (B1, B2, B3, C1, C2, C3) of a crown (N-BK7), and of a dense flint (SF11):
# the dispersion of the glass in a lens is what the wavelength interpolation has to follow
SELLMEIER = {
    "N-BK7": (1.03961212, 0.231792344, 1.01046945, 0.00600069867, 0.0200179144, 103.560653),
    "SF11": (1.73759695, 0.313747346, 1.89878101, 0.013188707, 0.0623068142, 155.23629),
}
VISIBLE_UM = [0.40, 0.42, 0.44, 0.45, 0.47, 0.49, 0.51, 0.535, 0.56, 0.59, 0.62, 0.65, 0.675]
BRIDGE_UM = [0.71, 0.75, 0.78]
INFRARED_UM = [
    0.80,
    0.86,
    0.91,
    0.92,
    0.93,
    0.96,
    1.0,
    1.05,
    1.09,
    1.10,
    1.12,
    1.16,
    1.2,
    1.25,
    1.3,
]
GLASS_PATH_MM = 200.0  # the path in glass, more than a 10x objective has: the test is severe


def refractive_index(glass: str, um: np.ndarray) -> np.ndarray:
    b1, b2, b3, c1, c2, c3 = SELLMEIER[glass]
    square = np.asarray(um) ** 2
    return np.sqrt(
        1 + b1 * square / (square - c1) + b2 * square / (square - c2) + b3 * square / (square - c3)
    )


def one_term_wavelength(um: float, glass: str) -> surrogate_file.Wavelength:
    """A surrogate at ``um`` whose only dispersive number is its optical path, a thickness of
    ``glass`` (the other coefficients are those of a unit relay)."""
    invariants = Invariants(5.0, 0.25)
    coefficients = {
        "position": np.array([1.0, 0.0]),
        "direction": np.array([-0.1, 1.0]),
        "path": np.array([GLASS_PATH_MM * float(refractive_index(glass, um))]),
    }
    transfer = RayTransfer(invariants, 0, coefficients)
    return surrogate_file.Wavelength(um, transfer, Clipping(invariants, 0, np.array([-1.0])), {})


def leave_one_out_path_error_mm(glass: str, grid: list[float], powers: tuple[int, ...]) -> float:
    """The worst error in the optical path, interpolating each interior wavelength from the rest."""
    entries = [one_term_wavelength(um, glass) for um in grid]
    worst = 0.0
    for index in range(1, len(entries) - 1):
        others = entries[:index] + entries[index + 1 :]
        found = surrogate_file.interpolate(others, grid[index], powers)
        error = (
            found.transfer.coefficients["path"][0] - entries[index].transfer.coefficients["path"][0]
        )
        worst = max(worst, abs(error))
    return worst


def test_the_usual_powers_follow_a_crown_glass_from_0_40_to_1_30_um():
    grid = VISIBLE_UM + BRIDGE_UM + INFRARED_UM

    error_mm = leave_one_out_path_error_mm("N-BK7", grid, INTERPOLATION_POWERS)

    assert error_mm < 1e-6  # 0.002 waves at 0.4 um, in 200 mm of glass


def test_the_usual_powers_cannot_follow_a_dense_flint_across_the_whole_range():
    """The limit that bands are for: 200 mm of SF11 gives 1 wave of error at 0.4 um."""
    grid = VISIBLE_UM + BRIDGE_UM + INFRARED_UM

    whole = leave_one_out_path_error_mm("SF11", grid, INTERPOLATION_POWERS)
    visible = leave_one_out_path_error_mm("SF11", VISIBLE_UM, INTERPOLATION_POWERS)
    wide = leave_one_out_path_error_mm("SF11", VISIBLE_UM, INTERPOLATION_POWERS_WIDE)

    assert whole > 1e-4 > visible > 10 * wide  # its own band is 10x better, wide powers 10x again
    assert wide < 1e-5 and len(VISIBLE_UM) >= INTERPOLATION_FEWEST


def banded_surrogate() -> surrogate_file.Surrogate:
    """Two bands of a dispersive file that meet at 0.78 um: 0.40 to 0.78 and 0.78 to 1.30."""
    entries = [one_term_wavelength(um, "N-BK7") for um in [*VISIBLE_UM, *BRIDGE_UM, *INFRARED_UM]]
    return surrogate_file.Surrogate(
        "banded",
        "vendor-bbl-derived",
        {},
        entries[0].transfer.invariants,
        10.0,
        0.0,
        30.0,
        entries,
        bands=[
            Band(0.40, 0.78, INTERPOLATION_POWERS_WIDE),
            Band(0.78, 1.30),
        ],
    )


def test_every_wavelength_is_interpolated_in_its_band_and_none_is_left_in_a_gap():
    """0.79 um, between the visible run's 0.78 and the infrared run's 0.80, is in the infrared
    band (raycrafter#299: the bands used to leave 0.78 to 0.80 um out)."""
    surrogate = banded_surrogate()

    for um in (0.52, 0.775, 0.79, 0.90):
        found = surrogate.at(um).transfer.coefficients["path"][0]
        expected = GLASS_PATH_MM * float(refractive_index("N-BK7", um))
        assert found == pytest.approx(expected, abs=1e-6)
    assert surrogate.at(0.78).um == 0.78  # the shared wavelength is the file's own entry
    for outside_um in (1.31, 0.39):
        with pytest.raises(ValueError, match="cannot interpolate"):
            surrogate.at(outside_um)


def test_the_bands_are_kept_in_the_file_and_a_file_of_one_band_is_unchanged(tmp_path):
    banded_surrogate().write(tmp_path / "banded.json")
    content = json.loads((tmp_path / "banded.json").read_text())
    assert content["version"] == 2  # a reader of version 1 (RayCrafter's) refuses it
    assert content["interpolation"]["bands"][0] == {
        "um": [0.4, 0.78],
        "powers": list(INTERPOLATION_POWERS_WIDE),
    }
    again = surrogate_file.read(tmp_path / "banded.json")
    assert again.bands == banded_surrogate().bands

    plain = banded_surrogate()
    plain.bands = None
    plain.write(tmp_path / "plain.json")
    plain_content = json.loads((tmp_path / "plain.json").read_text())
    assert "interpolation" not in plain_content and plain_content["version"] == 1
    assert surrogate_file.read(tmp_path / "plain.json").bands is None


def flint_runs(monkeypatch, surrogate: surrogate_file.Surrogate) -> dict:
    """The two runs' ``info`` of a flint's surrogate (visible 0.40 to 0.78, infrared 0.80 to
    1.30 um), with ``fit_blackbox`` reading each wavelength's test rays from the surrogate's own
    entries as it stands now."""
    numbers = {w.um: index for index, w in enumerate(surrogate.wavelengths, start=1)}
    info = {
        "wavelengths": [{"number": number, "um": um} for um, number in numbers.items()],
        "bands": [
            {"name": "visible", "low_um": 0.40, "high_um": 0.78},
            {"name": "infrared", "low_um": 0.80, "high_um": 1.30},
        ],
    }
    inputs = np.array([[0.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.05]])
    truth = {w.um: w.transfer(inputs) for w in surrogate.wavelengths}
    by_number = {number: um for um, number in numbers.items()}

    def sampled(data, number, name):
        out, path = truth[by_number[number]]
        return inputs, out, path, np.zeros(len(inputs), bool)

    monkeypatch.setattr(fit_blackbox, "sampled_rays", sampled)
    monkeypatch.setattr(fit_blackbox, "launched_for", lambda data, info, number, name: inputs)
    return info


def flint_surrogate() -> surrogate_file.Surrogate:
    surrogate = banded_surrogate()
    surrogate.wavelengths = [one_term_wavelength(w.um, "SF11") for w in surrogate.wavelengths]
    surrogate.bands = None
    return surrogate


def test_bands_are_chosen_when_one_band_is_not_enough(monkeypatch):
    """A flint's dispersion: one band fails, the visible band needs the wide powers, and the
    infrared band, which the usual powers follow, keeps them."""
    surrogate = flint_surrogate()
    info = flint_runs(monkeypatch, surrogate)

    error, tried = fit_blackbox.choose_interpolation(surrogate, info, None)

    assert not fit_blackbox.within_limits(tried["one band"])
    assert fit_blackbox.within_limits(error)
    by_low = {band.low_um: band.powers for band in surrogate.bands}
    assert by_low[0.40] == INTERPOLATION_POWERS_WIDE
    # the infrared band starts at the visible run's last wavelength, so the bands meet
    assert by_low[0.78] == INTERPOLATION_POWERS
    assert [(band.low_um, band.high_um) for band in surrogate.bands] == [(0.40, 0.78), (0.78, 1.30)]
    assert list(error["by_band"]) == ["0.4 to 0.78 um", "0.78 to 1.3 um"]
    assert error["by_band"]["0.78 to 1.3 um"]["wavelengths"] == 1 + len(INFRARED_UM)

    # the check across the shared edge: 0.80 um left out, and the two bands compared at 0.78 um
    (edge,) = fit_blackbox.bridge_check(surrogate, info, None)
    assert (edge["edge_um"], edge["left_out_um"]) == (0.78, 0.80)
    assert fit_blackbox.within_limits(edge["leave_one_out"])
    assert fit_blackbox.within_limits(edge["agreement"]) and edge["agreement"]["rays"] == 2


def test_one_run_takes_the_wide_powers_where_the_usual_ones_are_not_enough(monkeypatch):
    surrogate = flint_surrogate()
    surrogate.wavelengths = [w for w in surrogate.wavelengths if w.um <= 0.78]
    info = flint_runs(monkeypatch, surrogate)
    del info["bands"]  # as a sampling in one run has it

    error, _tried = fit_blackbox.choose_interpolation(surrogate, info, None)

    assert fit_blackbox.within_limits(error)
    assert surrogate.bands == [Band(0.40, 0.78, INTERPOLATION_POWERS_WIDE)]


@pytest.mark.parametrize("ends_nm", [(400, 780), (400, 1300), (450, 1100), (680, 1600)])
@pytest.mark.parametrize("glass", ["N-BK7", "SF11"])
def test_the_wavelengths_a_plan_chooses_can_be_interpolated(ends_nm, glass):
    """200 mm of either glass, each wavelength left out in turn, with the powers the fit may use."""
    bands, _why = wavelength_bands([0.92, 0.70], Asked(*ends_nm))
    for band in bands:
        assert len(band) > len(INTERPOLATION_POWERS_WIDE) + 1
        error_mm = min(
            leave_one_out_path_error_mm(glass, band, powers)
            for powers in (INTERPOLATION_POWERS, INTERPOLATION_POWERS_WIDE)
        )
        assert error_mm / (band[0] * 1e-3) < fit_blackbox.PATH_LIMIT_WAVES / 5


def test_the_check_across_the_shared_edge_fails_where_the_bands_do_not_join(monkeypatch):
    """0.80 um sampled 0.002 mm (about 2.5 waves) off the glass: interpolated without it from
    0.78 um upwards it is that far off, and the infrared band, pulled by it, no longer meets the
    visible one at 0.78 um. Both are acceptance rows, so the fit fails."""
    surrogate = flint_surrogate()
    info = flint_runs(monkeypatch, surrogate)
    fit_blackbox.choose_interpolation(surrogate, info, None)
    off = next(w for w in surrogate.wavelengths if w.um == 0.80)
    off.transfer.coefficients["path"] = off.transfer.coefficients["path"] + 0.002
    flint_runs(monkeypatch, surrogate)  # the test rays at 0.80 um are the shifted ones

    (edge,) = fit_blackbox.bridge_check(surrogate, info, None)

    assert edge["leave_one_out"]["path_max_waves"] > fit_blackbox.PATH_LIMIT_WAVES
    assert edge["agreement"]["path_max_waves"] > fit_blackbox.PATH_LIMIT_WAVES
    for entry in surrogate.wavelengths:
        entry.fit_error = {"sampled": {"image_max_mm": 0.0, "path_max_waves": 0.0}}
    surrogate.source["interpolation_band_edges"] = [edge]
    surrogate.source["zemax_reference_rays"] = {
        "rays": 9,
        "rays_compared": 9,
        "image_max_mm": 0.0,
        "rays_wrongly_passed_or_blocked": 0,
    }
    failed = [row["name"] for row in fit_blackbox.acceptance(surrogate) if not row["ok"]]
    assert failed == [
        "0.78 um band edge, 0.8 um left out: path max (waves)",
        "0.78 um band edge, the two bands differ: path max (waves)",
    ]


def test_bands_that_meet_share_one_wavelength_and_others_are_not_an_edge():
    bands = banded_surrogate().bands
    surrogate = banded_surrogate()
    assert fit_blackbox.band_edges(surrogate) == [(bands[0], bands[1])]
    surrogate.bands = [Band(0.40, 0.78), Band(0.80, 1.30)]  # a gap: nothing to check across
    assert fit_blackbox.band_edges(surrogate) == []
    surrogate.bands = None
    assert fit_blackbox.band_edges(surrogate) == []


def fake_run(folder, wavelengths, rays, output_shift=0.0):
    """One band run's folder: ``info.json`` and ``samples.npz`` of ``wavelengths`` (um)."""
    folder.mkdir(parents=True)
    arrays = {"reference_pupil": np.zeros((2, 2))}
    for number, um in enumerate(wavelengths, start=1):
        arrays[f"w{number}_fit_normalised"] = rays
        arrays[f"w{number}_fit_path_mm"] = np.full(len(rays), um)
        arrays[f"w{number}_fit_output"] = um * rays + output_shift
        arrays[f"reference_w{number}_f1_x"] = np.full(2, um)
    np.savez(folder / "samples.npz", **arrays)
    info = {
        "archive": "Lens.zmx",
        "domain": {"pupil_radius_mm": 13.0, "largest_field_deg": 7.0},
        "surfaces": [{"surface": 1}],
        "box_surface": 2,
        "settings_as_authored": {"fields": []},
        "wavelengths": [{"number": n, "um": um} for n, um in enumerate(wavelengths, start=1)],
        "reference": [
            {"wavelength": n, "um": um, "field": 1} for n, um in enumerate(wavelengths, start=1)
        ],
    }
    (folder / "info.json").write_text(json.dumps(info))


def test_band_runs_are_merged_in_order_of_wavelength(tmp_path):
    rays = np.arange(8.0).reshape(2, 4)
    fake_run(tmp_path / "infrared", [0.80, 1.0, 1.3], rays)
    fake_run(tmp_path / "visible", [0.40, 0.5, 0.78], rays)
    (tmp_path / "info.json").write_text("{}")  # an older single run beside them is ignored

    info, data = fit_blackbox.load_samples(tmp_path)

    assert [entry["um"] for entry in info["wavelengths"]] == [0.40, 0.5, 0.78, 0.80, 1.0, 1.3]
    assert [entry["number"] for entry in info["wavelengths"]] == [1, 2, 3, 4, 5, 6]
    assert [row["wavelength"] for row in info["reference"]] == [1, 2, 3, 4, 5, 6]
    assert data["w4_fit_path_mm"][0] == 0.80 and data["reference_w2_f1_x"][0] == 0.5
    assert info["bands"] == [
        {"name": "visible", "low_um": 0.40, "high_um": 0.78},
        {"name": "infrared", "low_um": 0.80, "high_um": 1.3},
    ]


def test_band_runs_of_other_rays_or_a_failed_run_are_refused(tmp_path):
    rays = np.arange(8.0).reshape(2, 4)
    fake_run(tmp_path / "infrared", [0.80, 1.0], rays)
    fake_run(tmp_path / "visible", [0.40, 0.5], rays + 1)
    with pytest.raises(ValueError, match="other rays"):
        fit_blackbox.load_samples(tmp_path)

    (tmp_path / "visible" / "info.json").write_text(json.dumps({"failed": "Traceback ..."}))
    with pytest.raises(ValueError, match="visible failed: Traceback"):
        fit_blackbox.load_samples(tmp_path)


def test_a_wavelength_two_runs_share_is_taken_once_if_the_lens_did_the_same_in_both(tmp_path):
    rays = np.arange(8.0).reshape(2, 4)
    fake_run(tmp_path / "same" / "400-612nm", [0.40, 0.612], rays)
    fake_run(tmp_path / "same" / "612-1300nm", [0.612, 1.3], rays)
    info, data = fit_blackbox.load_samples(tmp_path / "same")
    assert [entry["um"] for entry in info["wavelengths"]] == [0.40, 0.612, 1.3]
    assert [row["wavelength"] for row in info["reference"]] == [1, 2, 3]
    assert data["w3_fit_path_mm"][0] == 1.3 and "w4_fit_path_mm" not in data

    fake_run(tmp_path / "other" / "400-612nm", [0.40, 0.612], rays)
    fake_run(tmp_path / "other" / "612-1300nm", [0.612, 1.3], rays, output_shift=1e-6)
    with pytest.raises(ValueError, match="differ at the wavelength they share"):
        fit_blackbox.load_samples(tmp_path / "other")


def test_a_sampling_that_failed_or_was_stopped_is_not_fitted(tmp_path):
    """A single run that failed once ended in an error about a missing file, and of two planned
    runs one alone was fitted, for half of the wavelengths, without a word."""
    rays = np.arange(8.0).reshape(2, 4)
    fake_run(tmp_path / "one", [0.40, 0.5], rays)
    record, samples = tmp_path / "one" / "info.json", tmp_path / "one" / "samples.npz"
    good, content = record.read_text(), samples.read_bytes()
    record.write_text(json.dumps({"failed": "Traceback ...\nRuntimeError: no licence\n"}))
    with pytest.raises(ValueError, match="failed: RuntimeError: no licence\nSample the lens again"):
        fit_blackbox.load_samples(tmp_path / "one")
    record.write_text(good)
    samples.write_bytes(content[: len(content) // 2])
    with pytest.raises(ValueError, match="damaged"):
        fit_blackbox.load_samples(tmp_path / "one")
    samples.unlink()
    with pytest.raises(ValueError, match="no samples.npz"):
        fit_blackbox.load_samples(tmp_path / "one")

    fake_run(tmp_path / "two" / "400-612nm", [0.40, 0.612], rays)
    record = tmp_path / "two" / "400-612nm" / "info.json"
    plan = {"bands_um": [[0.40, 0.612], [0.612, 1.3]]}
    record.write_text(json.dumps(json.loads(record.read_text()) | {"plan": plan}))
    with pytest.raises(ValueError, match="lacks the samples of 612-1300nm"):
        fit_blackbox.load_samples(tmp_path / "two")
    fake_run(tmp_path / "two" / "612-1300nm", [0.612, 1.3], rays)
    assert len(fit_blackbox.load_samples(tmp_path / "two")[0]["bands"]) == 2


def test_a_probe_of_other_files_than_the_samples_is_refused():
    """An archive can hold two lenses, and a maker's new file can have the old one's name."""
    box = {"name": "a.ZBB", "sha256": "1"}
    files = {"zar_sha256": "1", "lens_file": "a.zmx", "black_boxes": {"in_zemax": [box]}}
    placed = files | {"black_boxes": {"in_zemax": [box], "placed": ["a.ZBB"]}}
    assert fit_blackbox.same_maker_files(files, placed)
    assert fit_blackbox.same_maker_files(None, files)  # samples made before this was recorded
    assert fit_blackbox.same_maker_files({"zar_sha256": "1"}, files)
    for other in (
        {"zar_sha256": "2"},
        {"lens_file": "b.zmx"},
        {"black_boxes": {"in_zemax": [box | {"sha256": "2"}]}},
    ):
        assert not fit_blackbox.same_maker_files(files, files | other)
