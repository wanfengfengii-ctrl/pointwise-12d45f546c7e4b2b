import json
import sqlite3
from dataclasses import asdict

from release.sheet import FrozenNote, ProofRow, ProofSnapshot
from transcript.revisions import CueRef
from transcript.timing import CueInterval


def initialize_archive(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS proofs (
            number INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot TEXT NOT NULL
        )
    ''')


def store_proof(db: sqlite3.Connection, snapshot: ProofSnapshot) -> int:
    payload = json.dumps(asdict(snapshot), ensure_ascii=False, separators=(',', ':'))
    cursor = db.execute('INSERT INTO proofs (snapshot) VALUES (?)', (payload,))
    return cursor.lastrowid


def load_proof(db: sqlite3.Connection, number: int) -> ProofSnapshot | None:
    if type(number) is not int or not 0 < number < 2**63:
        return None
    row = db.execute('SELECT snapshot FROM proofs WHERE number = ?', (number,)).fetchone()
    if row is None:
        return None
    data = json.loads(row[0])
    rows = []
    for item in data['rows']:
        notes = tuple(FrozenNote(note['note_id'], CueRef(**note['source']), note['text'])
                      for note in item['notes'])
        rows.append(ProofRow(item['cue_id'], item['ordinal'], CueInterval(**item['interval']),
                             item['text'], notes))
    return ProofSnapshot(data['round_id'], data['track'], data['revision'], tuple(rows))
