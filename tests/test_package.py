"""The package can be imported."""

import whitebox_maker


def test_package_says_what_it_is():
    """The package has a description, which the documentation shows."""
    assert "white box" in whitebox_maker.__doc__
