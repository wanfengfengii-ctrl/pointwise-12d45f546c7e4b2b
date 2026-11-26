import sqlite3
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey


@dataclass(frozen=True)
class EditorialEvidence:
    edge: CandidateEdge
    text: str


def initialize_evidence(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS editorial_evidence (
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (track, old_id, new_id, source_id, target_id),
            FOREIGN KEY (track, old_id, new_id, source_id, target_id)
                REFERENCES candidate_edges (track, old_id, new_id, source_id, target_id)
        )
    ''')


def store_edge_evidence(db: sqlite3.Connection, key: PairKey, evidence: EditorialEvidence) -> None:
    db.execute('''
        INSERT INTO editorial_evidence VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (track, old_id, new_id, source_id, target_id) DO NOTHING
    ''', (*key.values(), evidence.edge.source.cue_id, evidence.edge.target.cue_id, evidence.text))


def load_pair_evidence(db: sqlite3.Connection, key: PairKey) -> dict[CandidateEdge, str]:
    rows = db.execute('''
        SELECT source_id, target_id, text FROM editorial_evidence
        WHERE track = ? AND old_id = ? AND new_id = ? ORDER BY source_id, target_id
    ''', key.values())
    return {key.edge(source, target): text for source, target, text in rows}
