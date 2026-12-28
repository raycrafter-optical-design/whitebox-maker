"""The black box surrogate, on a synthetic lens whose answer is known."""

from types import SimpleNamespace

import numpy as np
import pytest

from whitebox_maker import fit_blackbox, surrogate_file
from whitebox_maker.fit_blackbox import (
    box_length_mm,
    choose_order,
    edge_rays,
    largest,
    launched,
    own_field_angles_deg,
    reference_check,
    root_mean_square,
    zemax_blocked,
)
from whitebox_maker.ray_transfer import Clipping, Invariants, RayTransfer

RADIUS_MM, SINE = 5.0, 0.25
FOCAL_MM, THICKNESS_MM, APERTURE_MM = 50.0, 10.0, 4.0


def random_rays(count: int, seed: int) -> np.ndarray:
    """Rays (n, 4) uniform over the domain."""
    generator = np.random.default_rng(seed)
    radius = np.sqrt(generator.random((count, 2))) * [RADIUS_MM, SINE]
    angle = 2 * np.pi * generator.random((count, 2))
    x, y = radius * np.cos(angle), radius * np.sin(angle)
    return np.column_stack([x[:, 0], y[:, 0], x[:, 1], y[:, 1]])


def thin_lens(rays: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A paraxial lens on the input plane, then ``THICKNESS_MM``, with an aperture behind it."""
    r, d = rays[:, :2], rays[:, 2:]
    d_out = d - r / FOCAL_MM
    r_out = r + THICKNESS_MM * d_out
    path = THICKNESS_MM - (r * r).sum(1) / (2 * FOCAL_MM)
    blocked = np.hypot(*r_out.T) > APERTURE_MM
    return np.hstack([r_out, d_out]), path, blocked


def synthetic() -> surrogate_file.Surrogate:
    """The surrogate fitted to the synthetic lens."""
    invariants = Invariants(RADIUS_MM, SINE)
    rays = random_rays(4000, 1)
    out, path, blocked = thin_lens(rays)
    transfer = RayTransfer(invariants, 2)
    transfer.fit(rays[~blocked], out[~blocked], path[~blocked])
    clipping = Clipping(invariants, 2)
    clipping.fit(rays, blocked)
    entry = surrogate_file.Wavelength(0.8, transfer, clipping, {})
    return surrogate_file.Surrogate(
        "synthetic", "full-prescription", {}, invariants, THICKNESS_MM, 0.0, 60.0, [entry]
    )


def test_a_written_file_traces_as_the_lens_does(tmp_path):
    synthetic().write(tmp_path / "lens.json")
    surrogate = surrogate_file.read(tmp_path / "lens.json")

    rays = random_rays(2000, 2)
    out, path, good = surrogate.trace(rays, 0.8)
    expected_out, expected_path, blocked = thin_lens(rays)

    assert np.mean(good == ~blocked) > 0.995
    np.testing.assert_allclose(out[good], expected_out[good], atol=1e-10)
    np.testing.assert_allclose(path[good], expected_path[good], atol=1e-10)
    assert np.isnan(out[~good]).all()


def test_paraxial_numbers_come_from_the_fit():
    paraxial = synthetic().paraxial(0.8)

    assert paraxial["effective_focal_length_mm"] == pytest.approx(FOCAL_MM)
    # A thin lens on the input plane: both principal planes and its image of that plane are there
    assert paraxial["rear_principal_plane_z_mm"] == pytest.approx(0.0, abs=1e-9)
    assert paraxial["front_principal_plane_z_mm"] == pytest.approx(0.0, abs=1e-9)
    assert paraxial["exit_pupil_z_mm"] == pytest.approx(0.0, abs=1e-9)


def test_rays_outside_the_domain_are_not_extrapolated():
    out, _, good = synthetic().trace(np.array([[RADIUS_MM * 1.01, 0.0, 0.0, 0.0]]), 0.8)

    assert not good[0]
    assert np.isnan(out).all()


def test_a_wavelength_the_file_lacks_is_refused():
    with pytest.raises(ValueError, match="no wavelength 0.9 um and cannot interpolate"):
        synthetic().trace(random_rays(2, 3), 0.9)


def test_another_file_is_refused(tmp_path):
    (tmp_path / "other.json").write_text('{"format": "something"}', encoding="utf-8")

    with pytest.raises(ValueError, match="not a blackbox-ray-transfer file"):
        surrogate_file.read(tmp_path / "other.json")


def test_box_length_from_the_same_ray_on_two_planes():
    at_box = {"y": 3.0, "m": -0.04, "n": 0.9992, "error": 0}
    after = {**at_box, "y": 3.0 - 0.04 / 0.9992 * 50.89}
    probe = {"found": {"box surface": 2, "ray agreement": {"by_field_and_pupil": {}}}}
    probe["found"]["ray agreement"]["by_field_and_pupil"] = {"2": [at_box], "3": [after]}

    assert box_length_mm(probe) == pytest.approx(50.89)


def test_launched_rays_follow_zemax_field_angles():
    ray = launched(np.array([[0.0, 1.0, 0.5, 0.0]]), 4.0, 10.0)[0]

    angle = np.radians(10.0)
    np.testing.assert_allclose(ray, [2.0, 0.0, 0.0, np.sin(angle)], atol=1e-15)


def dispersive(count: int) -> surrogate_file.Surrogate:
    """The synthetic surrogate at ``count`` wavelengths, its numbers varying as 1 / um²."""
    surrogate = synthetic()
    base = surrogate.wavelengths[0]
    entries = []
    for um in np.linspace(0.7, 1.1, count):
        coefficients = {
            key: value * (1 + 0.01 / um**2) for key, value in base.transfer.coefficients.items()
        }
        transfer = RayTransfer(surrogate.invariants, base.transfer.order, coefficients)
        entries.append(surrogate_file.Wavelength(float(um), transfer, base.clipping, {}))
    surrogate.wavelengths = entries
    return surrogate


def test_a_wavelength_between_the_files_own_is_interpolated():
    surrogate = dispersive(surrogate_file.INTERPOLATION_FEWEST)

    found = surrogate.at(0.913).transfer.coefficients["path"]

    expected = synthetic().wavelengths[0].transfer.coefficients["path"] * (1 + 0.01 / 0.913**2)
    np.testing.assert_allclose(found, expected, rtol=1e-8, atol=1e-10)


@pytest.mark.parametrize("um", [0.65, 1.15])
def test_nothing_is_extrapolated_in_wavelength(um):
    with pytest.raises(ValueError, match="cannot interpolate"):
        dispersive(surrogate_file.INTERPOLATION_FEWEST).at(um)


def test_no_ray_is_blocked_far_from_every_blocked_ray_sampled():
    invariants = Invariants(RADIUS_MM, SINE)
    rays = random_rays(4000, 4)
    clipping = Clipping(invariants, 2)
    clipping.fit(rays, np.hypot(rays[:, 0], rays[:, 1]) > 4.0)
    clipping.coefficients = np.eye(len(clipping.coefficients))[0]  # F = 1 everywhere

    blocked = clipping.blocked(np.array([[0.1, 0.0, 0.0, 0.0], [4.5, 0.0, 0.0, 0.0]]))

    assert list(blocked) == [False, True]


def test_the_edge_of_the_domain_is_labelled_as_the_sampled_rays_around_it():
    """In the domain's corners, where few rays fall, a clipping polynomial once passed rays that
    every ray around them says are stopped."""
    invariants = Invariants(RADIUS_MM, SINE)
    rays = random_rays(20_000, 5)

    edge, blocked = edge_rays(invariants, rays, thin_lens(rays)[2])

    assert invariants.inside(edge).all()
    assert blocked.any() and not blocked.all()
    assert np.mean(blocked == thin_lens(edge)[2]) > 0.98
    outward_corner = np.isclose(edge[:, 2], SINE) & np.isclose(edge[:, 0], RADIUS_MM)
    assert outward_corner.any() and blocked[outward_corner].all()


def test_a_vignetted_ray_counts_as_blocked():
    # Zemax gives a ray vignetted by a surface aperture error 0 and that surface's number
    data = {"w1_fit_error": np.array([0, 6, 0, 0]), "w1_fit_vignette": np.array([0, 0, 3, 0])}
    np.testing.assert_array_equal(zemax_blocked(data, "w1_fit_"), [False, True, True, False])


def test_error_summaries_of_no_rays_are_zero_not_a_crash():
    assert largest(np.array([])) == 0.0 and root_mean_square(np.array([])) == 0.0
    assert largest(np.array([1.0, 3.0])) == 3.0
    assert root_mean_square(np.array([3.0, 4.0])) == pytest.approx(np.sqrt(12.5))


def test_the_check_against_zemaxs_reference_rays_runs_and_finds_the_lens_right():
    """It once stopped at ``largest`` (a field angle had taken the name of the function)."""
    surrogate = synthetic()
    pupil = np.array([[0.0, 0.0], [0.5, 0.0], [0.0, -0.8]])
    field_deg = 3.0
    sine = np.sin(np.radians(field_deg))
    rays = np.column_stack([RADIUS_MM * pupil, np.zeros(3), np.full(3, sine)])
    out, _, blocked = thin_lens(rays)
    to_image_mm = surrogate.image_z_mm - surrogate.output_plane_z_mm
    image = out[:, :2] + to_image_mm * out[:, 2:] / np.sqrt(1 - (out[:, 2:] ** 2).sum(1))[:, None]
    data = {
        "reference_pupil": pupil,
        "reference_w1_f1_x": image[:, 0],
        "reference_w1_f1_y": image[:, 1],
        "reference_w1_f1_error": blocked.astype(int),
        "reference_w1_f1_vignette": np.zeros(3, int),
    }
    info = {
        "settings_as_authored": {
            "aperture_type": "EntrancePupilDiameter",
            "aperture_value": 2 * RADIUS_MM,
            "fields": [{"x": 0.0, "y": field_deg}],
        },
        "surfaces": [],
        "reference": [{"wavelength": 1, "field": 1, "hy": 1.0, "um": 0.8}],
    }

    result = reference_check(surrogate, info, data)

    assert result["rays"] == 3 and result["rays_compared"] == int((~blocked).sum())
    assert result["image_max_mm"] < 1e-6
    assert result["rays_wrongly_passed_or_blocked"] == 0

    # A position Zemax did not give is an error that is not known, not one of 0
    unknown = dict(data, reference_w1_f1_x=np.full(3, np.nan))
    assert np.isnan(reference_check(surrogate, info, unknown)["image_max_mm"])

    # The same rays as a wide field on x: a check that read only hy would launch them on the axis
    wide = {
        "reference_pupil": pupil[:, ::-1],
        "reference_wide_w1_f1_x": image[:, 1],
        "reference_wide_w1_f1_y": image[:, 0],
        "reference_wide_w1_f1_error": data["reference_w1_f1_error"],
        "reference_wide_w1_f1_vignette": data["reference_w1_f1_vignette"],
    }
    info["reference_wide"] = [{"wavelength": 1, "field": 1, "hx": 1.0, "hy": 0.0, "um": 0.8}]
    assert reference_check(surrogate, info, wide, "reference_wide")["image_max_mm"] < 1e-6

    # A ray vignetted behind the box's output plane (surface 2 here) did get through the box; one
    # vignetted there or before did not
    info["output_surface"] = 2
    wide["reference_wide_w1_f1_vignette"] = np.where(blocked, 0, [0, 4, 0])
    behind = reference_check(surrogate, info, wide, "reference_wide")
    assert behind["rays_wrongly_passed_or_blocked"] == 0
    assert (
        behind["rays_compared"] == int((~blocked).sum()) - 1
    )  # it has no image position to compare
    wide["reference_wide_w1_f1_vignette"] = np.where(blocked, 0, [0, 2, 0])
    before = reference_check(surrogate, info, wide, "reference_wide")
    assert before["rays_wrongly_passed_or_blocked"] == 1
    assert before["worst_cut_beam_percent"] == pytest.approx(100 / 3)
    assert before["rays_wrong_in_whole_beams"] == 0

    # The fit stops a ray of a beam that Zemax passes whole
    if blocked.any():
        whole = dict(data, reference_w1_f1_error=np.zeros(3, int))
        stopped = reference_check(surrogate, info, whole)
        assert stopped["rays_wrong_in_whole_beams"] == int(blocked.sum())
        assert "worst_cut_beam_percent" not in stopped

    # Zemax gives no ray at all of a field whose chief ray is stopped: nothing to judge by
    wide["reference_wide_w1_f1_error"] = np.full(3, 6)
    none = reference_check(surrogate, info, wide, "reference_wide")
    assert none["rays"] == none["rays_wrongly_passed_or_blocked"] == 0
    assert none["fields_without_rays"] == 1


def test_the_files_own_fields_are_the_angles_zemax_was_given():
    """TL200-2P2's image heights (mm) were once read as degrees, and FTH100-1064's reference
    fields as its file's single field on axis: both failed the check against Zemax's rays."""
    angles = {"field_type": "Angle", "fields": [{"x": 0.0, "y": 0.0}, {"x": 3.0, "y": 4.0}]}
    heights = {"field_type": "RealImageHeight", "fields": [{"x": 0.0, "y": 11.0}]}
    assert own_field_angles_deg({"settings_as_authored": angles}) == [0.0, 5.0]

    info = {"settings_as_authored": heights, "field_angles_deg": [3.2]}
    assert own_field_angles_deg(info) == [3.2]
    with pytest.raises(ValueError, match="no angles recorded"):
        own_field_angles_deg({"settings_as_authored": heights, "field_angles_deg": None})

    # Mirrors removed, sampled before the angles were recorded: from the domain, which was always
    # 1.2 times the largest, and the reference rays
    info = {
        "settings_as_authored": {"field_type": "Angle", "fields": [{"x": 0.0, "y": 0.0}]},
        "unfolded_before_box": {"surfaces_removed": 11},
        "domain": {"pupil_radius_mm": 9.0, "largest_field_deg": 24.0},
        "reference": [{"hy": 0.0}, {"hy": 0.5}, {"hy": 1.0}, {"hy": 0.5}],
    }
    assert own_field_angles_deg(info) == pytest.approx([0.0, 10.0, 20.0])


def fake_orders(monkeypatch, path_errors: dict[int, float], whole_domain_mm=lambda order: 0.0):
    """Give each order its worst path error, and an image error in the whole domain."""
    tried, given = [], []

    def fake_fit(data, number, um, invariants, info, order, clipping):
        tried.append(order)
        whole = {"image_max_mm": whole_domain_mm(order), "path_max_waves": path_errors[order]}
        own = {"path_max_waves": path_errors[order]}
        given.append(clipping)
        return SimpleNamespace(
            fit_error={"lens_file": own, "sampled": whole}, clipping=f"edge {number}"
        )

    monkeypatch.setattr(fit_blackbox, "fit_wavelength", fake_fit)
    wavelengths = [{"number": 1, "um": 0.8}, {"number": 2, "um": 0.9}]
    return {"wavelengths": wavelengths, "edges given": given}, tried


def test_the_lowest_order_that_meets_the_path_target_is_chosen(monkeypatch, capsys):
    info, tried = fake_orders(monkeypatch, {7: 4e-3, 9: 8e-4, 11: 5e-5})

    _, choice = choose_order(None, None, info, orders=(7, 9, 11), target_waves=1e-3)

    assert tried == [7, 9, 9]  # order 7 is given up at the first wavelength
    assert info["edges given"] == [None, "edge 1", None]  # fitted once at each
    said = capsys.readouterr().out
    assert "order 7 is not enough" in said and "2 of 2: 900 nm" in said
    assert choice["order"] == 9 and choice["path_max_waves_by_order"] == {"7": 4e-3, "9": 8e-4}
    with pytest.raises(ValueError, match="no order up to 11"):
        choose_order(None, None, info, orders=(7, 9, 11), target_waves=1e-6)


def test_the_edge_of_the_lens_is_fitted_once_for_all_orders(monkeypatch):
    rays = random_rays(3000, 8)
    out, path, blocked = thin_lens(rays)
    monkeypatch.setattr(
        fit_blackbox, "sampled_rays", lambda *_arguments: (rays, out, path, blocked)
    )
    monkeypatch.setattr(fit_blackbox, "launched_for", lambda *_arguments: rays)
    info = {
        "field_angles_deg": [5.0],
        "own_pupil_radius_mm": 2.0,
        "surfaces": [{}, {}, {}, {"thickness": 50.0}],
        "output_surface": 3,
    }
    invariants = Invariants(RADIUS_MM, SINE)
    first = fit_blackbox.fit_wavelength(None, 1, 0.8, invariants, info, 2)
    monkeypatch.setattr(fit_blackbox, "edge_rays", None)  # it would stop if it were asked again
    second = fit_blackbox.fit_wavelength(None, 1, 0.8, invariants, info, 3, first.clipping)
    assert second.clipping is first.clipping and second.transfer.order == 3
    assert first.fit_error["sampled"]["image_max_mm"] < 1e-9

    monkeypatch.setattr(
        fit_blackbox, "sampled_rays", lambda *_a: (rays, out, path, np.ones(len(rays), bool))
    )
    with pytest.raises(ValueError, match="none of the rays at 800 nm got through"):
        fit_blackbox.fit_wavelength(None, 1, 0.8, invariants, info, 2)


def test_a_higher_order_is_tried_where_only_the_edge_of_the_domain_needs_it(monkeypatch):
    errors = {7: 5e-4, 9: 5e-5, 11: 5e-6}
    info, _ = fake_orders(monkeypatch, errors, lambda order: 1e-3 if order < 9 else 1e-6)
    assert choose_order(None, None, info, (7, 9, 11))[1]["order"] == 9
    # none is good enough there: the best is given, and ``acceptance`` says that it fails
    info, _ = fake_orders(monkeypatch, errors, lambda order: 1e-3)
    assert choose_order(None, None, info, (7, 9, 11))[1]["order"] == 11


def test_the_nearest_points_are_found_a_few_targets_at_a_time(monkeypatch):
    generator = np.random.default_rng(6)
    points, targets = generator.random((500, 3)), generator.random((40, 3))
    monkeypatch.setattr(fit_blackbox, "NEAREST_DISTANCES_AT_ONCE", 1500)  # three targets at once

    found = fit_blackbox.nearest_points(points, targets, 8)

    for target, chosen in zip(targets, found):
        nearest = np.argsort(((points - target) ** 2).sum(1))[:8]
        assert set(chosen) == set(nearest)


# ---------------------------------------------- what a verdict must not pass


def judged(**checks) -> list[str]:
    """What fails of a made-up fit in which everything is good but for ``checks``: the held-out
    rays (``sampled``), Zemax's own (``reference``) and those at the wide fields (``wide``)."""
    good = {"rays": 1000, "rays_compared": 900, "rays_wrongly_passed_or_blocked": 0}
    good |= {"image_max_mm": 1e-6, "path_max_waves": 1e-4}
    surrogate = synthetic()
    entry = surrogate.wavelengths[0]
    entry.fit_error = {"sampled": good}
    other = surrogate_file.Wavelength(0.9, entry.transfer, entry.clipping, {})
    other.fit_error = {"sampled": good | checks.get("sampled", {})}
    surrogate.wavelengths = [entry, other]
    surrogate.source["zemax_reference_rays"] = good | checks.get("reference", {})
    surrogate.source["zemax_wide_reference_rays"] = good | checks.get("wide", {})
    return [row["name"] for row in fit_blackbox.acceptance(surrogate) if not row["ok"]]


def test_a_good_fit_passes_with_a_few_rays_on_the_wrong_side_of_the_rim():
    a_few = {"rays_wrongly_passed_or_blocked": 3}
    assert judged(sampled=a_few, wide=a_few) == []


def test_a_few_rays_at_the_edge_may_be_wrong_only_where_the_lens_cuts_the_files_own_beam():
    """The FTH100-1064 cuts its own beam at 20 degrees: 6 rays, 0.01 mm from the edge, failed it."""
    wrong = {"rays_wrongly_passed_or_blocked": 6}
    cut = wrong | {"rays_wrong_in_whole_beams": 0, "worst_cut_beam_percent": 0.16}
    assert judged(reference=cut) == []

    (failed,) = judged(reference=cut | {"worst_cut_beam_percent": 5.0})
    assert "cuts the beam" in failed
    (failed,) = judged(reference=cut | {"rays_wrong_in_whole_beams": 1})
    assert "passes the whole beam" in failed
    (failed,) = judged(reference=wrong)  # not known where: none may be wrong
    assert "passes the whole beam" in failed


@pytest.mark.parametrize("where", ["sampled", "wide"])
def test_a_fit_that_stops_light_in_the_wrong_place_fails(where):
    """Every ray at the wide fields could once be wrong, and the fit still passed."""
    (failed,) = judged(**{where: {"rays_wrongly_passed_or_blocked": 500}})
    assert "wrongly passed or blocked (%)" in failed


def test_a_fit_that_was_not_compared_with_zemaxs_own_rays_fails():
    """With all of them untraced nothing was compared, and "no error" counted as a pass."""
    nothing = {"rays": 0, "rays_compared": 0, "image_max_mm": 0.0}
    assert "not checked" in judged(reference=nothing)[0]
    surrogate = synthetic()
    surrogate.wavelengths[0].fit_error = {
        "sampled": {"rays": 0, "image_max_mm": 0.0, "path_max_waves": 0.0}
    }
    assert (
        "not checked" in [r["name"] for r in fit_blackbox.acceptance(surrogate) if not r["ok"]][0]
    )


@pytest.mark.parametrize("where", ["sampled", "reference", "wide"])
def test_an_error_that_is_not_a_number_fails(where):
    assert len(judged(**{where: {"image_max_mm": float("nan")}})) == 1


def test_an_error_that_is_not_a_number_is_not_lost_on_the_way():
    assert np.isnan(fit_blackbox.worst([0.0, float("nan"), 1.0]))
    assert fit_blackbox.worst(value for value in (0.0, 2.0)) == 2.0


def test_the_user_is_told_in_words_how_well_the_rim_is_known():
    surrogate = synthetic()
    sampled = {"rays": 1000, "rays_wrongly_passed_or_blocked": 0}
    surrogate.wavelengths[0].fit_error = {"sampled": sampled}
    assert "every test ray" in fit_blackbox.about_the_rim(surrogate)
    surrogate.source["zemax_wide_reference_rays"] = sampled | {"rays_wrongly_passed_or_blocked": 2}
    assert "0.2 % of the test rays" in fit_blackbox.about_the_rim(surrogate)
    surrogate.source["zemax_wide_reference_rays"]["rays_wrongly_passed_or_blocked"] = 100
    assert "too many" in fit_blackbox.about_the_rim(surrogate)
