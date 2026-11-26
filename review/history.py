import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey
from transcript.revisions import validate_identifier
from transcript.storage import transaction


@dataclass(frozen=True)
class ReviewRound:
    round_id: str
    track: str


@dataclass(frozen=True)
class ReviewChoice:
    round_id: str
    pair: PairKey
    edge: CandidateEdge


@dataclass(frozen=True)
class ConfirmationInstance:
    """一条正式确认的具体实例，sequence 是勘误撤销时识别实例的依据。"""
    sequence: int
    choice: ReviewChoice


def initialize_review_history(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS review_rounds (
            round_id TEXT PRIMARY KEY NOT NULL,
            track TEXT NOT NULL,
            UNIQUE (round_id, track)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS review_confirmations (
            sequence INTEGER PRIMARY KEY,
            round_id TEXT NOT NULL,
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            UNIQUE (round_id, track, old_id, new_id, source_id, target_id),
            FOREIGN KEY (round_id, track) REFERENCES review_rounds (round_id, track),
            FOREIGN KEY (track, old_id, new_id, source_id, target_id)
                REFERENCES candidate_edges (track, old_id, new_id, source_id, target_id)
        )
    ''')


def register_review_round(db: sqlite3.Connection, round_id: str, track: str) -> ReviewRound:
    validate_identifier(round_id, '校对轮')
    validate_identifier(track, '音轨号')
    with transaction(db, write=True):
        existing = load_review_round(db, round_id)
        if existing and existing.track != track:
            raise ValueError('该校对轮已经绑定其他音轨')
        if existing is None:
            db.execute('INSERT INTO review_rounds VALUES (?, ?)', (round_id, track))
    return ReviewRound(round_id, track)


def load_review_round(db: sqlite3.Connection, round_id: str) -> ReviewRound | None:
    row = db.execute('SELECT track FROM review_rounds WHERE round_id = ?', (round_id,)).fetchone()
    return ReviewRound(round_id, row[0]) if row else None


def append_confirmation(db: sqlite3.Connection, choice: ReviewChoice) -> None:
    db.execute('''
        INSERT INTO review_confirmations (round_id, track, old_id, new_id, source_id, target_id)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (round_id, track, old_id, new_id, source_id, target_id) DO NOTHING
    ''', (choice.round_id, *choice.pair.values(), choice.edge.source.cue_id, choice.edge.target.cue_id))


def list_confirmations(db: sqlite3.Connection, round_id: str) -> tuple[ReviewChoice, ...]:
    return tuple(item.choice for item in list_confirmation_instances(db, round_id))


def list_confirmation_instances(db: sqlite3.Connection, round_id: str) -> tuple[ConfirmationInstance, ...]:
    rows = db.execute('''
        SELECT sequence, track, old_id, new_id, source_id, target_id
        FROM review_confirmations WHERE round_id = ? ORDER BY sequence
    ''', (round_id,))
    instances = []
    for sequence, track, old, new, source, target in rows:
        pair = PairKey(track, old, new)
        instances.append(ConfirmationInstance(
            sequence, ReviewChoice(round_id, pair, pair.edge(source, target))))
    return tuple(instances)


def delete_confirmation_instances(db: sqlite3.Connection, round_id: str, sequences: Iterable[int]) -> None:
    db.executemany(
        'DELETE FROM review_confirmations WHERE round_id = ? AND sequence = ?',
        ((round_id, sequence) for sequence in sequences),
    )
