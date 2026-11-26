import sqlite3
from dataclasses import dataclass

from transcript.revisions import CueRef


@dataclass(frozen=True)
class PairKey:
    track: str
    old: str
    new: str

    def values(self) -> tuple[str, str, str]:
        return self.track, self.old, self.new

    def edge(self, source: str, target: str) -> 'CandidateEdge':
        return CandidateEdge(CueRef(self.track, self.old, source), CueRef(self.track, self.new, target))


@dataclass(frozen=True)
class CandidateEdge:
    source: CueRef
    target: CueRef


@dataclass(frozen=True)
class PairSet:
    key: PairKey
    edges: tuple[CandidateEdge, ...]


def initialize_pairs(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS candidate_pairs (
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            PRIMARY KEY (track, old_id, new_id),
            FOREIGN KEY (track, old_id) REFERENCES transcript_revisions (track, revision),
            FOREIGN KEY (track, new_id) REFERENCES transcript_revisions (track, revision)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS candidate_edges (
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            PRIMARY KEY (track, old_id, new_id, source_id, target_id),
            FOREIGN KEY (track, old_id, new_id) REFERENCES candidate_pairs (track, old_id, new_id),
            FOREIGN KEY (track, old_id, source_id) REFERENCES transcript_cues (track, revision, cue_id),
            FOREIGN KEY (track, new_id, target_id) REFERENCES transcript_cues (track, revision, cue_id)
        )
    ''')


def store_pair_set(db: sqlite3.Connection, pair: PairSet) -> None:
    db.execute('''
        INSERT INTO candidate_pairs VALUES (?, ?, ?)
        ON CONFLICT (track, old_id, new_id) DO NOTHING
    ''', pair.key.values())
    db.executemany('''
        INSERT INTO candidate_edges VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (track, old_id, new_id, source_id, target_id) DO NOTHING
    ''', ((*pair.key.values(), edge.source.cue_id, edge.target.cue_id) for edge in pair.edges))


def load_pair_set(db: sqlite3.Connection, key: PairKey, *, include_withdrawn: bool = False) -> PairSet | None:
    if db.execute('''
        SELECT 1 FROM candidate_pairs WHERE track = ? AND old_id = ? AND new_id = ?
    ''', key.values()).fetchone() is None:
        return None
    withdrawn_filter = '' if include_withdrawn else '''
        AND NOT EXISTS (
            SELECT 1 FROM correction_withdrawn AS w
            WHERE w.track = candidate_edges.track
              AND w.old_id = candidate_edges.old_id
              AND w.new_id = candidate_edges.new_id
              AND w.source_id = candidate_edges.source_id
              AND w.target_id = candidate_edges.target_id
        )
    '''
    rows = db.execute(f'''
        SELECT source_id, target_id FROM candidate_edges
        WHERE track = ? AND old_id = ? AND new_id = ?{withdrawn_filter}
        ORDER BY source_id, target_id
    ''', key.values())
    return PairSet(key, tuple(key.edge(source, target) for source, target in rows))
