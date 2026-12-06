import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source, key_region
from space_map_data.extrasolar.galaxies.nuclei import Nuclei, no_members, star
from space_map_data.extrasolar.registry import RETIRED, Registry
from tests.extrasolar.conftest import (
    GAIA,
    HIP,
    centre,
    claim,
    gaia_rows,
    hip_rows,
    id_of,
    offset,
)

RA, DEC = centre(5_000_777)
GAIA_DR4 = Source(
    "gaia", "gaia", "dr4", home=1, kind="star", supersedes=(("gaia", "dr3"),)
)


def with_astrometry(rows: pa.Table, values: list[dict]) -> pa.Table:
    """`rows` with the parallax and pmra of `values` in mas and mas/yr, each
    error 0.1, the galaxy probability of Gaia's classifier, whether Gaia
    lists it as a galaxy candidate, and the type of its DR4 orbit."""
    columns = {
        "parallax_error": [0.1] * len(values),
        "pmra": [v.get("pmra", 0.0) for v in values],
        "pmra_error": [0.1] * len(values),
        "pmdec": [0.0] * len(values),
        "pmdec_error": [0.1] * len(values),
        "classprob_dsc_combmod_galaxy": [v.get("galaxy") for v in values],
    }
    rows = rows.append_column(
        "in_galaxy_candidates",
        pa.array([v.get("candidate") for v in values], pa.bool_()),
    ).append_column(
        "nss_solution_type", pa.array([v.get("orbit") for v in values], pa.string())
    )
    rows = rows.set_column(
        rows.schema.get_field_index("parallax"),
        "parallax",
        pa.array([v.get("parallax", 0.6) for v in values], pa.float32()),
    )
    for name, column in columns.items():
        rows = rows.append_column(name, pa.array(column, pa.float32()))
    return rows


def stars(
    places: list[tuple[float, float]], values: list[dict], ids: list | None = None
) -> pa.Table:
    """Gaia rows at `places`; `values` may also hold the row's `claims`."""
    ids = ids or list(range(1, len(places) + 1))
    found = [
        {"id": i, "ra": p[0], "dec": p[1], "claims": v.get("claims")}
        for i, p, v in zip(ids, places, values, strict=True)
    ]
    return with_astrometry(gaia_rows(found), values)


class TestStar:
    """A row is a star when its parallax or motion is significant, Gaia does
    not call it a galaxy and does not list it as a galaxy candidate."""

    def test_rule(self):
        rows = stars(
            [(RA, DEC)] * 8,
            [
                {"pmra": 5.0},
                {"parallax": 2.0},
                {},
                {"pmra": 5.0, "galaxy": 0.9},
                {"pmra": 5.0, "galaxy": 0.1},
                {"pmra": 0.5},
                {"pmra": 5.0, "galaxy": 0.1, "candidate": True},
                {"pmra": 5.0, "candidate": False},
            ],
        )
        assert star(rows, no_members()).tolist() == [
            True,
            True,
            False,
            False,
            True,
            False,
            False,
            True,
        ]

    def test_a_row_with_a_dr4_orbit_is_a_star(self):
        """Even where Gaia calls it a galaxy: the star systems look its star
        up by its DR4 id."""
        rows = stars(
            [(RA, DEC)] * 3,
            [
                {"orbit": "SB1"},
                {"orbit": "Orbital", "galaxy": 0.9, "candidate": True},
                {"galaxy": 0.9},
            ],
        )
        assert star(rows, no_members()).tolist() == [True, True, False]

    def test_a_parallax_over_20_sigma_outranks_the_galaxy_flags(self):
        rows = stars(
            [(RA, DEC)] * 3,
            [
                {"parallax": 2.5, "galaxy": 0.9, "candidate": True},
                {"parallax": 2.5, "candidate": True},
                {"parallax": 1.5, "galaxy": 0.9},
            ],
        )
        assert star(rows, no_members()).tolist() == [True, True, False]

    def test_a_member_of_a_pair_is_a_star(self):
        """Even where Gaia calls it a galaxy and its astrometry is weak."""
        values = [
            {"galaxy": 0.9, "candidate": True, "claims": [claim("gaia", "dr3", 7)]},
            {"galaxy": 0.9, "claims": [claim("gaia", "dr3", 8)]},
            {"galaxy": 0.9},
        ]
        rows = stars([(RA, DEC)] * 3, values)
        members = np.array([5, 7], np.int64)
        assert star(rows, members).tolist() == [True, False, False]
        assert not star(rows, no_members()).any()


class TestDrop:
    def test_rows_at_a_centre(self):
        nuclei = Nuclei(np.array([RA]), np.array([DEC]))
        places = [
            offset(RA, DEC, 0.5, 30.0),
            offset(RA, DEC, 1.0, 200.0),
            offset(RA, DEC, 60.0, 0.0),
            (RA, DEC),
        ]
        rows = stars(places, [{}, {"pmra": 3.0}, {}, {"galaxy": 1.0, "pmra": 8.0}])
        rows = pa.concat_tables([rows, rows.slice(0, 1)])
        rows = rows.set_column(
            rows.schema.get_field_index("match_ra"),
            "match_ra",
            pa.array([*rows["match_ra"].to_pylist()[:4], float("nan")]),
        )
        (kept,) = list(nuclei.drop([rows]))
        # The nucleus and the galaxy go; the star, the row 1′ off and the row
        # with no position stay.
        assert kept["catalogue_id"].to_pylist() == ["2", "3", "1"]
        assert nuclei.counts == {"dropped": 2, "kept as stars": 1}

    def test_the_members_are_read_once_at_a_centre(self):
        read = []

        def members() -> np.ndarray:
            read.append(1)
            return np.array([1], np.int64)

        nuclei = Nuclei(np.array([RA]), np.array([DEC]), members)
        far = stars([offset(RA, DEC, 60.0, 0.0)], [{}])
        assert list(nuclei.drop([far])) == [far] and not read
        values = [{"galaxy": 0.9, "claims": [claim("gaia", "dr3", i)]} for i in (1, 2)]
        rows = stars([(RA, DEC)] * 2, values)
        kept = [b["catalogue_id"].to_pylist() for b in nuclei.drop([rows, rows])]
        assert kept == [["1"], ["1"]] and read == [1]

    def test_a_centre_with_no_position(self):
        nuclei = Nuclei(np.array([RA, np.nan]), np.array([DEC, 0.0]))
        (kept,) = list(nuclei.drop([stars([(RA, DEC)], [{}])]))
        assert kept.num_rows == 0

    def test_no_centres(self):
        rows = stars([(RA, DEC)], [{}])
        nuclei = Nuclei(np.zeros(0), np.zeros(0))
        assert list(nuclei.drop([rows])) == [rows]


class TestRetired:
    def test_a_nucleus_id_retires(self, root, ingest):
        places = [(RA, DEC), offset(RA, DEC, 60.0, 0.0)]
        rows = stars(places, [{}, {}])
        ingest([(GAIA, rows)])
        at_centre, off = id_of(root, GAIA, 1), id_of(root, GAIA, 2)
        assert at_centre and off
        nuclei = Nuclei(np.array([RA]), np.array([DEC]))
        (kept,) = nuclei.drop([rows])
        result = ingest([(GAIA, kept)], max_retired=1)
        assert id_of(root, GAIA, 1) == 0
        assert id_of(root, GAIA, 2) == off
        assert result.entry["counts"]["retired"] == 1


def retired(root, id_: int) -> bool:
    states = Registry(root).id_states([int(key_region(np.array([id_]))[0])])
    return bool(states.has_status(np.array([id_]), RETIRED)[0])


class TestDr4:
    """The DR4 rows of a galaxy centre claim DR3 ids through
    dr3_neighbourhood. A dropped row claims nothing, so no DR3 ID of a
    nucleus lives on in DR4."""

    OFF = offset(RA, DEC, 60.0, 0.0)

    def dr3(self, ingest, root) -> tuple[int, int]:
        ingest([(GAIA, stars([(RA, DEC), self.OFF], [{}, {}]))])
        return id_of(root, GAIA, 1), id_of(root, GAIA, 2)

    def dr4(self, values: list[dict]) -> pa.Table:
        return stars([(RA, DEC), self.OFF], values, ids=[101, 102])

    def test_the_switch_retires_a_nucleus(self, root, ingest):
        at_centre, off = self.dr3(ingest, root)
        rows = self.dr4(
            [
                {"pmra": 8.0, "galaxy": 0.9, "claims": [claim("gaia", "dr3", 1)]},
                {"claims": [claim("gaia", "dr3", 2)]},
            ]
        )
        (kept,) = Nuclei(np.array([RA]), np.array([DEC])).drop([rows])
        # A star of another catalogue claims the nucleus' DR3 id too.
        place = {"ra": RA, "dec": DEC, "claims": [claim("gaia", "dr3", 1)]}
        hip = hip_rows([{"id": 5, **place}])
        result = ingest([(GAIA_DR4, kept), (HIP, hip)], max_retired=1)
        assert id_of(root, GAIA_DR4, 101) == 0
        assert id_of(root, GAIA_DR4, 102) == off == id_of(root, GAIA, 2)
        # The star takes the DR3 id on a new ID; the nucleus' ID retires.
        assert id_of(root, GAIA, 1) == id_of(root, HIP, 5) not in (0, at_centre)
        assert retired(root, at_centre)
        assert result.entry["counts"]["retired"] == 1

    def test_a_retired_nucleus_stays_retired(self, root, ingest):
        at_centre, off = self.dr3(ingest, root)
        nuclei = Nuclei(np.array([RA]), np.array([DEC]))
        (dr3_kept,) = nuclei.drop([stars([(RA, DEC), self.OFF], [{}, {}])])
        ingest([(GAIA, dr3_kept)], max_retired=1)
        assert id_of(root, GAIA, 1) == 0
        rows = self.dr4(
            [
                {"pmra": 8.0, "candidate": True, "claims": [claim("gaia", "dr3", 1)]},
                {"claims": [claim("gaia", "dr3", 2)]},
            ]
        )
        (kept,) = nuclei.drop([rows])
        assert kept["catalogue_id"].to_pylist() == ["102"]
        ingest([(GAIA_DR4, kept)])
        assert id_of(root, GAIA_DR4, 101) == 0
        assert id_of(root, GAIA_DR4, 102) == off
        assert retired(root, at_centre)

    def test_a_star_that_claims_a_retired_nucleus_gets_a_new_id(self, root, ingest):
        at_centre, _ = self.dr3(ingest, root)
        nuclei = Nuclei(np.array([RA]), np.array([DEC]))
        (dr3_kept,) = nuclei.drop([stars([(RA, DEC), self.OFF], [{}, {}])])
        ingest([(GAIA, dr3_kept)], max_retired=1)
        # The centre is gone, so the rule keeps the row.
        rows = self.dr4(
            [
                {"pmra": 8.0, "claims": [claim("gaia", "dr3", 1)]},
                {"claims": [claim("gaia", "dr3", 2)]},
            ]
        )
        ingest([(GAIA_DR4, rows)])
        assert id_of(root, GAIA_DR4, 101) not in (0, at_centre)
