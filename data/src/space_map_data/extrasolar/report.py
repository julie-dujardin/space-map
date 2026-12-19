"""The text report of one ingest, and the tally of events that recur per row."""

import logging

# Events of a kind that a log line names beside its count.
LOG_EXAMPLES = 3
# The heading of the section of a report file that lists every event.
EVENTS_HEADING = "Every event"


def _count(value: int) -> str:
    return f"{value:,}"


class Tally:
    """Events that recur once per row, by kind. The log gets one line per
    kind, with its count and a few examples; a report lists every event."""

    def __init__(self, title: str) -> None:
        self.title = title
        # Kind → (example, text) of each event.
        self.kinds: dict[str, list[tuple[str, str]]] = {}
        # Events of each kind that `log` has counted.
        self._logged: dict[str, int] = {}

    def add(self, kind: str, example: str, text: str = "") -> None:
        """One event: `example` names it in the log, `text` (else `example`)
        in a report."""
        self.kinds.setdefault(kind, []).append((example, text or example))

    def __len__(self) -> int:
        return sum(map(len, self.kinds.values()))

    def texts(self) -> list[str]:
        return [text for events in self.kinds.values() for _, text in events]

    def log(self, logger: logging.Logger, level: int = logging.WARNING) -> None:
        """Log each kind that has events since the last call: their count
        and the first few."""
        for kind, events in self.kinds.items():
            new = events[self._logged.get(kind, 0) :]
            if not new:
                continue
            self._logged[kind] = len(events)
            shown = ", ".join(example for example, _ in new[:LOG_EXAMPLES])
            more = ", …" if len(new) > LOG_EXAMPLES else ""
            logger.log(
                level,
                "%s: %s: %s, e.g. %s%s",
                self.title,
                kind,
                _count(len(new)),
                shown,
                more,
            )

    def lines(self, examples: int | None = LOG_EXAMPLES) -> list[str]:
        """The total, then each kind with its count and its first `examples`
        events, all of them with None."""
        out = [f"{self.title}: {_count(len(self))}"]
        for kind, events in self.kinds.items():
            out.append(f"  {kind}: {_count(len(events))}")
            out += [f"    {text}" for _, text in events[:examples]]
        return out


def render_report(
    entry: dict,
    merges: list[tuple[int, int, str]],
    retired: list[int],
    conflicts: Tally,
    examples: int,
    joins: Tally,
    moved: Tally,
    deleted: Tally,
) -> str:
    """Counts of the ingest, up to `examples` merges and retired IDs, and the
    joins, conflicts, moved claims and deleted links by kind with a few of
    each."""
    counts = entry["counts"]
    code = entry["commit"] or "unknown commit"
    lines = [
        f"Extrasolar ingest {entry['ingest']}, {entry['date']}",
        f"code {code}{' with changes' if entry['dirty'] else ''}",
        "complete input" if entry["complete"] else "partial input: no ID retired",
        "",
        (
            "source             rows      by id     by claim  by link   by position"
            "  new       parts"
        ),
    ]
    for source in entry["sources"]:
        lines.append(
            f"{source['source']:<18} {_count(source.get('rows', 0)):>9} "
            f"{_count(source.get('by_id', 0)):>9} {_count(source.get('by_claim', 0)):>9}"
            f" {_count(source.get('by_link', 0)):>9}"
            f" {_count(source.get('by_position', 0)):>12} "
            f"{_count(source.get('new', 0)):>9} {_count(source.get('parts', 0)):>9}"
        )
    lines += [
        "",
        " · ".join(f"{name} {_count(value)}" for name, value in counts.items()),
        "",
        *joins.lines(),
        f"merges: {_count(len(merges))}"
        + (", unreviewed: check them before publishing" if merges else ""),
    ]
    lines += [
        f"  {loser} → alias of {survivor}: {evidence}"
        for survivor, loser, evidence in merges[:examples]
    ]
    lines.append(f"retired: {_count(len(retired))}")
    lines += [f"  {id_}" for id_ in retired[:examples]]
    lines += conflicts.lines() + moved.lines() + deleted.lines()
    return "\n".join(lines) + "\n"


def render_events(*tallies: Tally) -> str:
    """Every event of each tally, by kind: the part of the report file that
    the log does not echo."""
    lines = ["", EVENTS_HEADING]
    for tally in tallies:
        lines += ["", *tally.lines(None)]
    return "\n".join(lines) + "\n"
