"""SQLAlchemy ORM model for the named places on a body's surface."""

import datetime
from enum import StrEnum

from sqlalchemy import JSON, ForeignKey, Integer, String, case, cast
from sqlalchemy.orm import Mapped, mapped_column

from space_map_data.constants.nomenclature.continents import Continent
from space_map_data.models.object import Base


class FeatureSource(StrEnum):
    """Who lists a feature. An ingest step writes the rows of its own source only."""

    iau = "iau"  # Gazetteer of Planetary Nomenclature
    gcat = "gcat"  # launch sites and pads of the General Catalog
    telescopes = "telescopes"  # constants/nomenclature/observatories.yaml


class Feature(Base):
    """A named place on the surface of a body.

    ``feature_type_code`` is a key of ``constants.nomenclature.feature_types``,
    which has the names of the type.
    """

    __tablename__ = "features"

    # The number that the IAU gives the feature, else a slug.
    feature_id: Mapped[str] = mapped_column(primary_key=True)
    source: Mapped[FeatureSource] = mapped_column(String, index=True)
    object_id: Mapped[str | None] = mapped_column(
        ForeignKey("objects.id"), default=None, index=True
    )  # parent body in objects table
    parent_feature_id: Mapped[str | None] = mapped_column(
        ForeignKey("features.feature_id"), default=None, index=True
    )  # parent feature (e.g. crater for a Satellite Feature)
    # Group page that stands in for the page of the feature, where it has none.
    group_slug: Mapped[str | None] = mapped_column(default=None)
    wikidata_qid: Mapped[str | None] = mapped_column(
        default=None, index=True
    )  # Wikidata entity QID
    name: Mapped[str] = mapped_column()  # feature name
    unicode_name: Mapped[str | None] = mapped_column(
        default=None
    )  # feature name (Unicode)
    # Longer name in the source, where the map shows a code.
    full_name: Mapped[str | None] = mapped_column(default=None)
    target: Mapped[str] = mapped_column(index=True)  # celestial body name
    approval_date: Mapped[datetime.date | None] = mapped_column(default=None)
    origin: Mapped[str | None] = mapped_column(default=None)  # name origin/etymology
    diameter: Mapped[float | None] = mapped_column(default=None)  # diameter [km]
    # Size of the map label [m], where no diameter is measured.
    label_extent_m: Mapped[int | None] = mapped_column(default=None)
    # False where the map shows the feature only while it is selected.
    has_label: Mapped[bool] = mapped_column(default=True)
    # Distinct launches from a launch site or pad.
    launches: Mapped[int | None] = mapped_column(default=None)
    # Of a telescope, as `constants.nomenclature.observatories` defines them.
    kind: Mapped[str | None] = mapped_column(default=None)
    aperture_m: Mapped[float | None] = mapped_column(default=None)
    first_light: Mapped[str | None] = mapped_column(default=None)  # partial ISO date
    ended: Mapped[str | None] = mapped_column(default=None)  # partial ISO date
    under_construction: Mapped[bool | None] = mapped_column(default=None)
    # Credits key ("openstreetmap" | "mpc-observatories") of a position not from the item.
    position_source: Mapped[str | None] = mapped_column(default=None)
    mpc_code: Mapped[str | None] = mapped_column(default=None)
    operator_qids: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), default=None
    )
    types: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), default=None
    )
    works: Mapped[list[dict[str, str]] | None] = mapped_column(
        JSON(none_as_null=True), default=None
    )
    center_lon: Mapped[float | None] = mapped_column(
        default=None
    )  # center longitude [deg]
    center_lat: Mapped[float | None] = mapped_column(
        default=None
    )  # center latitude [deg]
    feature_type_code: Mapped[str | None] = mapped_column(default=None)  # e.g. "AA"
    min_lon: Mapped[float | None] = mapped_column(default=None)  # bounding box [deg]
    max_lon: Mapped[float | None] = mapped_column(default=None)
    min_lat: Mapped[float | None] = mapped_column(default=None)
    max_lat: Mapped[float | None] = mapped_column(default=None)
    ethnicity: Mapped[str | None] = mapped_column(default=None)  # name origin ethnicity
    continent: Mapped[Continent | None] = mapped_column(
        String, default=None
    )  # name origin continent
    quad_name: Mapped[str | None] = mapped_column(default=None)  # quadrangle name
    quad_code: Mapped[str | None] = mapped_column(default=None)  # quadrangle code

    @property
    def page_qid(self) -> str | None:
        """The Wikidata item that the feature's own page is about. A feature
        without a page has its item for its names only."""
        return None if self.group_slug else self.wikidata_qid

    @property
    def public_id(self) -> int | str:
        """The id as the exported files and the URLs have it."""
        return int(self.feature_id) if self.feature_id.isdigit() else self.feature_id


# Of two labels of one size that collide on the map, the later one shows: the most
# launched pad, the largest telescope, an observatory (it has no `kind`) over a
# telescope beside it.
FEATURE_ORDER = (
    case(
        (Feature.source == FeatureSource.iau, cast(Feature.feature_id, Integer)),
        else_=0,
    ),
    Feature.launches,
    Feature.kind.is_(None),
    Feature.aperture_m,
    Feature.feature_id,
)


def feature_id_order(feature_id: str) -> tuple[int, str]:
    """Sorts ids as numbers where they are numbers."""
    return (int(feature_id) if feature_id.isdigit() else 0, feature_id)
