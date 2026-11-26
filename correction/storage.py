"""版对勘误的存储：已撤候选、勘误依据和逐轮撤销记录。

已撤候选只是被标记为不再有效，原始候选边和编辑依据仍保留在
``candidate_edges`` / ``editorial_evidence`` 中，重投同一依据不会恢复候选。
"""
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey

# 已撤候选的复合主键，供 comparison.pairs 等低层模块直接过滤，避免循环导入。
_WITHDRAWN_COLUMNS = ('track', 'old_id', 'new_id', 'source_id', 'target_id')


@dataclass(frozen=True)
class WithdrawnEdge:
    edge: CandidateEdge
    reason: str
    created_at: str


@dataclass(frozen=True)
class CorrectionRecord:
    record_id: int
    key: PairKey
    reason: str
    created_at: str
    # 每轮撤销的正式确认实例 sequence，以及当时要求必保的确认实例 sequence。
    revoked_sequences: dict[str, tuple[int, ...]]
    kept_sequences: dict[str, tuple[int, ...]]


def initialize_corrections(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS correction_withdrawn (
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (track, old_id, new_id, source_id, target_id)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS correction_records (
            record_id INTEGER PRIMARY KEY AUTOINCREMENT,
            track TEXT NOT NULL,
            old_id TEXT NOT NULL,
            new_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS correction_record_revocations (
            record_id INTEGER NOT NULL,
            round_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('revoked', 'kept')),
            PRIMARY KEY (record_id, round_id, sequence, role)
        )
    ''')


def withdrawn_edge_keys(db: sqlite3.Connection, key: PairKey) -> set[tuple[str, str]]:
    """该版对当前已撤候选的 (原出现号, 替代出现号) 集合，不含已删除的边。"""
    rows = db.execute('''
        SELECT source_id, target_id FROM correction_withdrawn
        WHERE track = ? AND old_id = ? AND new_id = ?
    ''', key.values())
    return {(source, target) for source, target in rows}


def list_withdrawn_edges(db: sqlite3.Connection, key: PairKey) -> tuple[WithdrawnEdge, ...]:
    rows = db.execute('''
        SELECT source_id, target_id, reason, created_at
        FROM correction_withdrawn
        WHERE track = ? AND old_id = ? AND new_id = ?
        ORDER BY source_id, target_id
    ''', key.values())
    return tuple(
        WithdrawnEdge(key.edge(source, target), reason, created_at)
        for source, target, reason, created_at in rows
    )


def mark_edge_withdrawn(db: sqlite3.Connection, key: PairKey, source_id: str,
                        target_id: str, reason: str, created_at: str) -> None:
    db.execute('''
        INSERT INTO correction_withdrawn
            (track, old_id, new_id, source_id, target_id, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (track, old_id, new_id, source_id, target_id) DO NOTHING
    ''', (*key.values(), source_id, target_id, reason, created_at))


def insert_correction_record(
    db: sqlite3.Connection,
    key: PairKey,
    reason: str,
    created_at: str,
    revoked: dict[str, Iterable[int]],
    kept: dict[str, Iterable[int]],
) -> int:
    cursor = db.execute('''
        INSERT INTO correction_records (track, old_id, new_id, reason, created_at)
        VALUES (?, ?, ?, ?, ?)
    ''', (*key.values(), reason, created_at))
    record_id = cursor.lastrowid
    rows = []
    for round_id, sequences in revoked.items():
        rows.extend((record_id, round_id, sequence, 'revoked') for sequence in sequences)
    for round_id, sequences in kept.items():
        rows.extend((record_id, round_id, sequence, 'kept') for sequence in sequences)
    db.executemany('''
        INSERT INTO correction_record_revocations (record_id, round_id, sequence, role)
        VALUES (?, ?, ?, ?)
    ''', rows)
    return record_id


def list_correction_records(db: sqlite3.Connection, key: PairKey) -> tuple[CorrectionRecord, ...]:
    rows = db.execute('''
        SELECT record_id, reason, created_at FROM correction_records
        WHERE track = ? AND old_id = ? AND new_id = ? ORDER BY record_id
    ''', key.values()).fetchall()
    if not rows:
        return ()
    detail = db.execute('''
        SELECT record_id, round_id, sequence, role FROM correction_record_revocations
        WHERE record_id IN (
            SELECT record_id FROM correction_records
            WHERE track = ? AND old_id = ? AND new_id = ?
        ) ORDER BY record_id, round_id, sequence
    ''', key.values())
    revoked: dict[int, dict[str, list[int]]] = {}
    kept: dict[int, dict[str, list[int]]] = {}
    for record_id, round_id, sequence, role in detail:
        bucket = revoked if role == 'revoked' else kept
        bucket.setdefault(record_id, {}).setdefault(round_id, []).append(sequence)
    records = []
    for record_id, reason, created_at in rows:
        records.append(CorrectionRecord(
            record_id, key, reason, created_at,
            {round_id: tuple(sequences) for round_id, sequences in revoked.get(record_id, {}).items()},
            {round_id: tuple(sequences) for round_id, sequences in kept.get(record_id, {}).items()},
        ))
    return tuple(records)


def apply_correction(
    db: sqlite3.Connection,
    key: PairKey,
    reason: str,
    created_at: str,
    withdrawn_edges: Iterable[CandidateEdge],
    revoked_sequences: dict[str, Iterable[int]],
    kept_sequences: dict[str, Iterable[int]],
) -> int:
    """在调用方的写事务内落账：标记候选、删除确认实例并写勘误依据。"""
    for edge in withdrawn_edges:
        mark_edge_withdrawn(db, key, edge.source.cue_id, edge.target.cue_id, reason, created_at)
    for round_id, sequences in revoked_sequences.items():
        from review.history import delete_confirmation_instances
        delete_confirmation_instances(db, round_id, sequences)
    return insert_correction_record(db, key, reason, created_at, revoked_sequences, kept_sequences)
