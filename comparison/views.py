import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from comparison.evidence import load_pair_evidence
from comparison.pairs import PairKey, load_pair_set
from transcript.catalog import get_revision
from transcript.revisions import Cue, Revision


@dataclass(frozen=True)
class ComparisonRow:
    source: Cue
    candidates: tuple[tuple[Cue, str], ...]


@dataclass(frozen=True)
class PairView:
    key: PairKey
    old: Revision
    new: Revision
    rows: tuple[ComparisonRow, ...]


def build_pair_view(db: sqlite3.Connection, key: PairKey) -> PairView | None:
    pair = load_pair_set(db, key)
    if pair is None:
        return None
    old = get_revision(db, key.track, key.old)
    new = get_revision(db, key.track, key.new)
    targets = {cue.ref: cue for cue in new.in_original_order()}
    evidence = load_pair_evidence(db, key)
    by_source = defaultdict(list)
    for edge in pair.edges:
        by_source[edge.source].append((targets[edge.target], evidence[edge]))
    rows = tuple(
        ComparisonRow(cue, tuple(sorted(by_source[cue.ref], key=lambda item: item[0].ordinal)))
        for cue in old.in_original_order()
    )
    return PairView(key, old, new, rows)
