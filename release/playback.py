import sqlite3
from dataclasses import asdict

from release.archive import load_proof
from release.sheet import ProofSnapshot


class ProofNotFound(LookupError):
    pass


def read_proof(db: sqlite3.Connection, number: int) -> ProofSnapshot:
    proof = load_proof(db, number)
    if proof is None:
        raise ProofNotFound(number)
    return proof


def build_subtitle_output(proof: ProofSnapshot) -> dict:
    return {
        'round_id': proof.round_id,
        'track': proof.track,
        'revision': proof.revision,
        'rows': [
            {'cue_id': row.cue_id, 'ordinal': row.ordinal, 'start_ms': row.interval.start_ms,
             'end_ms': row.interval.end_ms, 'text': row.text,
             'notes': [asdict(note) for note in row.notes]}
            for row in proof.rows
        ],
    }
