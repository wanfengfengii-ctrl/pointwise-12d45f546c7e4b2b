import sqlite3
from collections.abc import Iterable

from comparison.evidence import EditorialEvidence, load_pair_evidence, store_edge_evidence
from comparison.pairs import PairKey, PairSet, load_pair_set, store_pair_set
from transcript.catalog import are_adjacent, get_revision
from transcript.storage import transaction


class PairRejected(ValueError):
    pass


def register_pair(db: sqlite3.Connection, key: PairKey, evidence: Iterable[EditorialEvidence]) -> PairSet:
    with transaction(db, write=True):
        if not are_adjacent(db, key.track, key.old, key.new):
            raise PairRejected('须指定同轨相邻两版')
        old = get_revision(db, key.track, key.old)
        new = get_revision(db, key.track, key.new)
        sources = {cue.ref for cue in old.in_original_order()}
        targets = {cue.ref for cue in new.in_original_order()}
        known = load_pair_evidence(db, key)
        additions = {}
        for item in evidence:
            if not isinstance(item, EditorialEvidence):
                raise PairRejected('候选须提供对应两端和编辑依据')
            if item.edge.source not in sources or item.edge.target not in targets:
                raise PairRejected('候选必须引用同轨所报两版的实际出现')
            if not isinstance(item.text, str) or not item.text.strip():
                raise PairRejected('编辑依据不能为空')
            if item.edge in known and known[item.edge] != item.text:
                raise PairRejected('该对应已经登记其他编辑依据')
            known[item.edge] = item.text
            additions[item.edge] = item
        store_pair_set(db, PairSet(key, tuple(additions)))
        for item in additions.values():
            store_edge_evidence(db, key, item)
        result = load_pair_set(db, key)
    return result
