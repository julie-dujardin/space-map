"""Tests for the maps from a source's names of places to the listed places."""

import pytest

from space_map_data.constants.nomenclature import discovery_places
from space_map_data.constants.nomenclature.observatories import ground_places


def test_every_place_is_in_the_manifest():
    assert discovery_places.all_slugs() <= {place.slug for place in ground_places()}


class TestAsteroids:
    """A survey that used one telescope of a site is credited to that telescope."""

    @pytest.mark.parametrize(
        ("site", "discoverers", "credit"),
        [
            (
                "mount-lemmon",
                "Mt. Lemmon Survey",
                ("mount-lemmon-survey", ["Mount Lemmon Survey"]),
            ),
            ("palomar", "NEAT", ("samuel-oschin-telescope", ["NEAT"])),
            ("haleakala", "NEAT", ("haleakala", ["NEAT"])),
            (
                "la-silla",
                "E. W. Elst, G. Pizarro",
                ("la-silla", ["E. W. Elst", "G. Pizarro"]),
            ),
        ],
    )
    def test_credit(self, site, discoverers, credit):
        assert discovery_places.asteroid_credit(site, discoverers) == credit


class TestComets:
    """Only a survey with one place counts, wherever it is in the name."""

    @pytest.mark.parametrize(
        ("name", "places"),
        [
            ("P/2013 R3-A (Catalina-PANSTARRS)", {"PANSTARRS": "pan-starrs"}),
            ("C/2013 A1 (Siding Spring)", {"Siding Spring": "siding-spring"}),
            ("C/2022 Q2 (ATLAS)", {}),
            ("C/1949 N1 (Bappu-Bok-Newkirk)", {}),
            ("C/2022 U3 (Bok)", {"Bok": "bok-telescope"}),
        ],
    )
    def test_places(self, name, places):
        assert discovery_places.comet_places(name) == places


class TestExoplanets:
    """The telescope where the archive names one we list, else its site."""

    @pytest.mark.parametrize(
        ("facility", "telescope", "slug"),
        [
            ("La Silla Observatory", "3.6 m ESO Telescope", "eso-3-6m"),
            ("La Silla Observatory", "Multiple Telescopes", "la-silla"),
            ("W. M. Keck Observatory", "10 m Keck I Telescope", "keck"),
            ("Gemini Observatory", "Multiple Telescopes", None),
            ("SuperWASP", "Canon 200mm f/1.8L", None),
        ],
    )
    def test_place(self, facility, telescope, slug):
        assert discovery_places.exoplanet_place(facility, telescope) == slug


def test_the_places_of_a_moon_that_slashes_part():
    facility = "Subaru/Gemini/Magellen telescopes, Mauna Kea, Hawaii, USA"
    places = {"subaru", "gemini-north", "magellan-telescopes"}
    assert discovery_places.moon_places(facility) == places


def test_a_moon_can_have_several_places():
    facility = "Ondrojov Observatory, Czech Republic; Sopot; La Sille Station, Chile"
    assert discovery_places.moon_places(facility) == {"ondrejov", "la-silla"}
