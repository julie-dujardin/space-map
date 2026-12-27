"""SQLAlchemy ORM model for the MPC's discovery circumstances."""

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from space_map_data.models.object.base import Base

if TYPE_CHECKING:
    from space_map_data.models.object.main import Object


class MPCDiscovery(Base):
    """The official discovery of one numbered minor planet.

    The date is the night of the discovery observation, which can be earlier
    than the find on the plates (Pluto, Eris) and later than the first
    observation of the orbit's arc.
    """

    __tablename__ = "mpc_discoveries"

    object_id: Mapped[str] = mapped_column(ForeignKey("objects.id"), primary_key=True)
    date: Mapped[str]  # YYYY-MM-DD
    # The MPC's own spelling, which varies for one place ("Mauna Kea",
    # "Maunakea") and is cut at 18 characters beside a naming citation.
    site: Mapped[str | None] = mapped_column(default=None)
    # People as "E. W. Elst, G. Pizarro", or the name of a survey or observatory.
    discoverers: Mapped[str]

    object: Mapped[Object] = relationship(back_populates="mpc_discovery")
