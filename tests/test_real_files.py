"""Refit real lenses and compare with the fit files made before. Skipped unless the environment
variable ``WHITEBOX_MAKER_REAL_FILES`` gives a folder that holds, for each lens:

- ``samples_range/<lens>/``: its samples (``whitebox-maker sample --range``),
- ``probe_output/<lens, or the maker's file name without its suffix>/probe.json``,
- ``surrogates_range/<lens>.json``: the fit file to compare with.

No such file is part of this repository. It takes some minutes.
"""

import os
from pathlib import Path

import numpy as np
import pytest

from whitebox_maker import fit_blackbox, surrogate_file

FOLDER = os.environ.get("WHITEBOX_MAKER_REAL_FILES")
LENSES = sorted(p.stem for p in Path(FOLDER, "surrogates_range").glob("*.json")) if FOLDER else []
RAYS = 20_000
TOLERANCE_MM = 1e-6
TOLERANCE_WAVES = 1e-6
# A fit file made with another clipping polynomial than is fitted now has the same transfer, but
# a few rays at its rim may be passed by one and not the other
CLIPPING_DIFFERENCE = 2e-3  # the share of rays that may be

pytestmark = pytest.mark.skipif(not LENSES, reason="WHITEBOX_MAKER_REAL_FILES is not set")


def domain_rays(invariants) -> np.ndarray:
    """Rays (n, 4) uniform over the domain."""
    generator = np.random.default_rng(1)
    radius = np.sqrt(generator.random((RAYS, 2))) * [invariants.radius_mm, invariants.sine]
    angle = 2 * np.pi * generator.random((RAYS, 2))
    x, y = radius * np.cos(angle), radius * np.sin(angle)
    return np.column_stack([x[:, 0], y[:, 0], x[:, 1], y[:, 1]])


@pytest.mark.parametrize("lens", LENSES or ["none"])
def test_a_refit_gives_the_fit_file_in_use(lens):
    folder = Path(FOLDER)
    old = surrogate_file.read(folder / "surrogates_range" / f"{lens}.json")
    probe = folder / "probe_output" / lens / "probe.json"
    if not probe.is_file():
        probe = folder / "probe_output" / Path(old.source["archive"]).stem / "probe.json"
    order = old.source["transfer_order"]["order"]

    new, _ = fit_blackbox.fit(folder / "samples_range" / lens, probe, (order,))

    assert [w.um for w in new.wavelengths] == [w.um for w in old.wavelengths]
    assert new.bands == old.bands
    assert (new.invariants.radius_mm, new.invariants.sine) == (
        old.invariants.radius_mm,
        old.invariants.sine,
    )
    assert new.output_plane_z_mm == pytest.approx(old.output_plane_z_mm, abs=TOLERANCE_MM)
    assert new.image_z_mm == pytest.approx(old.image_z_mm, abs=TOLERANCE_MM)
    rays = domain_rays(old.invariants)
    ums = [w.um for w in old.wavelengths]
    if len(ums) >= surrogate_file.INTERPOLATION_FEWEST:
        ums += [(a + b) / 2 for a, b in zip(ums, ums[1:])]
    for um in ums:
        old_out, old_path, old_good = old.trace(rays, um)
        new_out, new_path, new_good = new.trace(rays, um)
        both = old_good & new_good
        if old.wavelengths[0].clipping.order != fit_blackbox.CLIPPING_ORDER:
            assert np.mean(old_good != new_good) < CLIPPING_DIFFERENCE
        else:
            np.testing.assert_array_equal(new_good, old_good)
        np.testing.assert_allclose(new_out[both, :2], old_out[both, :2], rtol=0, atol=TOLERANCE_MM)
        np.testing.assert_allclose(new_out[both, 2:], old_out[both, 2:], rtol=0, atol=1e-9)
        np.testing.assert_allclose(
            new_path[both], old_path[both], rtol=0, atol=TOLERANCE_WAVES * um * 1e-3
        )
