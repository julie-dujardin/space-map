import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.match import (
    GALAXY_KIND,
    GalaxyMatcher,
    Pairs,
    PositionMatcher,
)

# A key galaxy of semi-major axis 60″, axis ratio 0.5, major axis at 90°
# (east-west), at z = 0.02.
KEY_Z = 0.02


def pairs(
    separation,
    bearing=0.0,
    row_z=KEY_Z,
    key_z=KEY_Z,
    row_kind=GALAXY_KIND,
    ratio=0.5,
    angle=90.0,
    row_error=0.5,
) -> Pairs:
    n = len(separation)
    return Pairs(
        separation=np.asarray(separation, float),
        row_error=np.full(n, row_error),
        row_size=np.full(n, np.nan),
        row_mag=np.full(n, np.nan),
        row_kind=pa.array([row_kind] * n, pa.string()),
        key_error=np.full(n, 0.5),
        key_size=np.full(n, 60.0),
        key_mag=np.full(n, np.nan),
        key_kind=pa.array([GALAXY_KIND] * n, pa.string()),
        row_z=np.full(n, row_z, float),
        key_z=np.full(n, key_z, float),
        key_axis_ratio=np.full(n, ratio, float),
        key_position_angle=np.full(n, angle, float),
        bearing=np.full(n, bearing, float),
    )


def shifted(z: float, km_s: float) -> float:
    """The redshift `km_s` away from `z`."""
    return z + km_s / C * (1 + z)


class TestGalaxyMatcher:
    """Centre, part and a galaxy behind, on synthetic pairs."""

    matcher = GalaxyMatcher(n_sigma=3.0, min_error=1.0, find_parts=True)

    def test_the_centre_at_the_same_redshift_matches(self):
        # Combined error √2″: 3″ is 2.1σ, 5″ is 3.5σ.
        near, off = self.matcher.score(pairs([3.0, 5.0]))
        assert np.isfinite(near) and np.isnan(off)

    def test_another_redshift_is_another_galaxy(self):
        behind = pairs([0.5], row_z=shifted(KEY_Z, 2 * self.matcher.z_tolerance))
        assert np.isnan(self.matcher.score(behind)[0])
        assert not self.matcher.parts(behind)[0]

    def test_a_close_redshift_matches_with_a_worse_score(self):
        same, close = (
            self.matcher.score(pairs([1.0]))[0],
            self.matcher.score(
                pairs([1.0], row_z=shifted(KEY_Z, self.matcher.z_tolerance / 2))
            )[0],
        )
        assert np.isfinite(close) and close > same

    def test_an_unknown_redshift_matches_by_position(self):
        assert np.isfinite(self.matcher.score(pairs([1.0], row_z=np.nan))[0])
        assert np.isfinite(self.matcher.score(pairs([1.0], key_z=np.nan))[0])

    def test_a_blind_position_needs_two_redshifts(self):
        blind = GalaxyMatcher(blind_error=300.0)
        far = pairs([3000.0, 3000.0], row_z=KEY_Z, row_error=1000.0)
        assert np.isfinite(blind.score(far)[0])
        unknown = pairs([3000.0], key_z=np.nan, row_error=1000.0)
        assert np.isnan(blind.score(unknown)[0])
        assert np.isfinite(self.matcher.score(unknown)[0])

    def test_inside_the_ellipse_is_a_part(self):
        # Along the major axis (east) the ellipse reaches 60″, across it 30″.
        found = self.matcher.parts(pairs([50.0, 50.0, 25.0, 70.0], [90, 0, 0, 270]))
        assert found.tolist() == [True, False, True, False]

    def test_a_part_may_differ_by_the_galaxy_s_rotation(self):
        rotating = pairs([40.0], bearing=90.0, row_z=shifted(KEY_Z, 400.0))
        assert not self.matcher.parts(rotating)[0]
        wide = GalaxyMatcher(n_sigma=3.0, find_parts=True, part_z_tolerance=500.0)
        assert wide.parts(rotating)[0]
        assert np.isnan(wide.score(rotating)[0])

    def test_a_part_needs_both_redshifts(self):
        assert not self.matcher.parts(pairs([20.0], row_z=np.nan))[0]
        assert not self.matcher.parts(pairs([20.0], key_z=np.nan))[0]

    def test_a_centre_match_is_a_part_only_near_the_centre(self):
        found = pairs([3.0, 20.0], angle=np.nan)
        found.key_error = np.full(2, 10.0)
        found.key_size = np.full(2, np.nan)
        assert np.isfinite(self.matcher.score(found)).all()
        assert self.matcher.parts(found).tolist() == [True, False]

    def test_an_ellipse_without_an_angle_is_a_circle(self):
        found = self.matcher.parts(pairs([50.0, 50.0], [0, 90], angle=np.nan))
        assert found.tolist() == [True, True]

    def test_only_with_parts(self):
        matcher = GalaxyMatcher()
        assert not matcher.parts(pairs([20.0], 90))[0]
        assert matcher.key_radius(np.array([1.0]), np.array([60.0]))[0] == 0
        assert self.matcher.key_radius(
            np.array([1.0, 1.0]), np.array([60.0, np.nan])
        ).tolist() == [60.0, 0.0]

    def test_a_survey_spectrum_above_the_distance_limit_is_another_galaxy(self):
        limited = GalaxyMatcher(find_parts=True, limited=True)
        found = pairs([0.5, 0.5, 20.0], [0, 0, 90], row_z=0.3, key_z=np.nan)
        found.key_z_limit = np.array([0.01, 0.5, 0.01])
        assert np.isnan(limited.score(found)).tolist() == [True, False, True]
        found.key_z = np.full(3, 0.3)
        assert limited.parts(found).tolist() == [False, True, False]
        assert limited.keeps(found.row_z, found.key_z_limit).tolist() == [
            False,
            True,
            False,
        ]
        assert np.isfinite(self.matcher.score(found)[0])

    def test_a_limit_of_the_row_bounds_the_key(self):
        limited = GalaxyMatcher(limited=True)
        found = pairs([0.5], row_z=np.nan, key_z=0.3)
        found.row_z_limit = np.array([0.01])
        assert np.isnan(limited.score(found)[0])

    def test_a_galaxy_is_not_a_star(self):
        star = pairs([0.5, 20.0], [0, 90], row_kind="star")
        assert np.isnan(self.matcher.score(star)).all()
        assert not self.matcher.parts(star).any()


class TestExtentShare:
    """A galaxy's centre in two catalogues, a share of its extent apart."""

    matcher = GalaxyMatcher(n_sigma=3.0, min_error=1.0, extent_share=0.25)

    def sized(self, separation, row_size, key_size, **kwargs) -> Pairs:
        found = pairs(separation, **kwargs)
        found.row_size = np.full(len(separation), row_size, float)
        found.key_size = np.full(len(separation), key_size, float)
        return found

    def test_within_the_share_of_the_smaller_extent(self):
        # A quarter of 900″ is 225″.
        score = self.matcher.score(self.sized([80.0, 230.0], 900.0, 2200.0))
        assert np.isfinite(score[0]) and np.isnan(score[1])

    def test_a_small_galaxy_inside_a_large_one_is_another_galaxy(self):
        assert np.isnan(self.matcher.score(self.sized([80.0], 40.0, 2200.0))[0])

    def test_an_unknown_extent_takes_the_other(self):
        assert np.isfinite(self.matcher.score(self.sized([150.0], np.nan, 1000.0))[0])
        assert np.isnan(self.matcher.score(self.sized([150.0], np.nan, np.nan))[0])

    def test_it_needs_two_redshifts_that_agree(self):
        for kwargs in (
            {"row_z": np.nan},
            {"key_z": np.nan},
            {"row_z": shifted(KEY_Z, 2 * self.matcher.z_tolerance)},
        ):
            found = self.sized([80.0], 900.0, 2200.0, **kwargs)
            assert np.isnan(self.matcher.score(found)[0])

    def test_a_pair_within_the_position_error_scores_first(self):
        near, wide = self.matcher.score(self.sized([2.0, 80.0], 900.0, 2200.0))
        assert near < wide
        # 3σ is 4.24″: at the edge of the error and of the velocity
        # tolerance, against just past the error at one velocity.
        edge = shifted(KEY_Z, 0.99 * self.matcher.z_tolerance)
        row_z = np.array([edge, KEY_Z])
        near, wide = self.matcher.score(
            self.sized([4.2, 4.3], 900.0, 2200.0, row_z=row_z)
        )
        assert near < wide

    def test_the_radius_reaches_the_share_of_an_extent(self):
        error, size = np.array([1.0, 1.0, 1.0]), np.array([2200.0, 8.0, np.nan])
        base = GalaxyMatcher(n_sigma=3.0, min_error=1.0).radius(error, size)
        assert self.matcher.radius(error, size).tolist() == [550.0, base[1], base[2]]
        assert self.matcher.key_radius(error, size).tolist() == [550.0, 0.0, 0.0]

    def test_no_share_by_default(self):
        found = self.sized([80.0], 900.0, 2200.0)
        assert np.isnan(GalaxyMatcher(n_sigma=3.0, min_error=1.0).score(found)[0])


class TestDistanceShare:
    """A dwarf that a catalogue misplaces by more than its extent."""

    matcher = GalaxyMatcher(
        n_sigma=3.0, min_error=1.0, extent_share=0.25, distance_share=4.0
    )

    @staticmethod
    def placed(separation, row_modulus=21.3, key_size=260.0, **kwargs) -> Pairs:
        """Pairs of a row of extent 120″ at no redshift, both at 21.3 ± 0.1
        mag unless given."""
        found = pairs(separation, row_z=np.nan, **kwargs)
        n = len(separation)
        found.row_size = np.full(n, 120.0)
        found.key_size = np.full(n, key_size, float)
        found.row_modulus = np.full(n, row_modulus, float)
        found.row_modulus_error = np.full(n, 0.1)
        found.key_modulus = np.full(n, 21.3)
        found.key_modulus_error = np.full(n, 0.1)
        return found

    def test_within_the_share_of_the_smaller_extent_at_one_distance(self):
        # Four times 120″ is 480″.
        score = self.matcher.score(self.placed([306.0, 490.0]))
        assert np.isfinite(score[0]) and np.isnan(score[1])

    def test_it_needs_two_distances_that_agree(self):
        # 0.5 mag is 3.5σ of the combined 0.14.
        assert np.isnan(self.matcher.score(self.placed([306.0], row_modulus=21.8))[0])
        found = self.placed([306.0])
        found.key_modulus = np.full(1, np.nan)
        assert np.isnan(self.matcher.score(found)[0])

    def test_it_needs_both_extents(self):
        assert np.isnan(self.matcher.score(self.placed([306.0], key_size=np.nan))[0])

    def test_two_redshifts_that_disagree_are_two_galaxies(self):
        found = self.placed([306.0])
        found.row_z = np.full(1, shifted(KEY_Z, 2 * self.matcher.z_tolerance))
        assert np.isnan(self.matcher.score(found)[0])

    def test_it_scores_after_a_pair_of_the_extent_share(self):
        # 29″ is near the edge of the 30″ extent share, at a redshift near
        # the tolerance; the distance pair has no redshift.
        found = self.placed([29.0, 306.0])
        found.row_z = np.array([shifted(KEY_Z, 0.9 * self.matcher.z_tolerance), np.nan])
        inside, placed = self.matcher.score(found)
        assert inside < placed

    def test_the_radius_reaches_the_larger_share(self):
        error, size = np.array([1.0]), np.array([120.0])
        assert self.matcher.radius(error, size).tolist() == [480.0]
        assert self.matcher.key_radius(error, size).tolist() == [480.0]


class TestPairs:
    """A shape left out is unknown for every pair."""

    def test_defaults(self):
        found = Pairs(
            separation=np.array([1.0, 2.0]),
            row_error=np.full(2, 0.1),
            row_size=np.full(2, np.nan),
            row_mag=np.full(2, np.nan),
            row_kind=pa.nulls(2, pa.string()),
            key_error=np.full(2, 0.1),
            key_size=np.full(2, np.nan),
            key_mag=np.full(2, np.nan),
            key_kind=pa.nulls(2, pa.string()),
        )
        assert np.isnan(found.row_z).all() and found.bearing.size == 2
        assert np.isnan(found.key_z_limit).all()
        assert not PositionMatcher().parts(found).any()

    def test_position_matcher_has_no_extent_search(self):
        matcher = PositionMatcher()
        assert matcher.key_radius(np.array([1.0]), np.array([30.0]))[0] == 0
