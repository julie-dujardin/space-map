import logging

from space_map_data.extrasolar.report import Tally, render_events

logger = logging.getLogger(__name__)


class TestTally:
    """One log line per kind with its count and a few examples; a report
    lists every event."""

    def tally(self) -> Tally:
        found = Tally("conflicts")
        for n in range(5):
            found.add("taken", f"row {n}", f"row {n} claims a taken object")
        found.add("far", "row 9")
        return found

    def test_a_line_per_kind(self, caplog):
        with caplog.at_level(logging.WARNING):
            self.tally().log(logger)
        assert caplog.messages == [
            "conflicts: taken: 5, e.g. row 0, row 1, row 2, …",
            "conflicts: far: 1, e.g. row 9",
        ]

    def test_a_later_call_logs_only_the_new_events(self, caplog):
        found = self.tally()
        with caplog.at_level(logging.WARNING):
            found.log(logger)
            caplog.clear()
            found.add("far", "row 10")
            found.log(logger)
        assert caplog.messages == ["conflicts: far: 1, e.g. row 10"]
        assert len(found) == 7

    def test_the_report_lists_every_event(self):
        found = self.tally()
        assert found.lines()[:5] == [
            "conflicts: 6",
            "  taken: 5",
            "    row 0 claims a taken object",
            "    row 1 claims a taken object",
            "    row 2 claims a taken object",
        ]
        events = render_events(found)
        assert "    row 4 claims a taken object\n" in events
        assert events.endswith("  far: 1\n    row 9\n")
