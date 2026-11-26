import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from transcript.catalog import get_cue
from transcript.revisions import CueRef, Revision
from transcript.storage import transaction


class UnknownNoteCue(ValueError):
    pass


@dataclass(frozen=True)
class PronunciationNote:
    note_id: int
    source: CueRef
    text: str


def initialize_notes(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS pronunciation_notes (
            note_id INTEGER PRIMARY KEY,
            track TEXT NOT NULL,
            revision TEXT NOT NULL,
            cue_id TEXT NOT NULL,
            text TEXT NOT NULL,
            FOREIGN KEY (track, revision, cue_id) REFERENCES transcript_cues (track, revision, cue_id)
        )
    ''')
    db.execute('''
        CREATE INDEX IF NOT EXISTS notes_by_revision ON pronunciation_notes (track, revision, note_id)
    ''')


def record_note(db: sqlite3.Connection, source: CueRef, text: str) -> PronunciationNote:
    if not isinstance(text, str) or not text.strip():
        raise ValueError('备注不能为空')
    with transaction(db, write=True):
        if get_cue(db, source) is None:
            raise UnknownNoteCue('找不到备注所指的原出现')
        cursor = db.execute('''
            INSERT INTO pronunciation_notes (track, revision, cue_id, text) VALUES (?, ?, ?, ?)
        ''', (source.track, source.revision, source.cue_id, text))
        note = PronunciationNote(cursor.lastrowid, source, text)
    return note


def list_revision_notes(db: sqlite3.Connection, track: str, revision: str) -> tuple[PronunciationNote, ...]:
    rows = db.execute('''
        SELECT note_id, cue_id, text FROM pronunciation_notes
        WHERE track = ? AND revision = ? ORDER BY note_id
    ''', (track, revision))
    return tuple(PronunciationNote(note_id, CueRef(track, revision, cue_id), text)
                 for note_id, cue_id, text in rows)


def list_chain_notes(db: sqlite3.Connection, chain: Iterable[Revision]) -> tuple[PronunciationNote, ...]:
    return tuple(note for revision in chain
                 for note in list_revision_notes(db, revision.track, revision.revision))
