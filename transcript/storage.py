import sqlite3
from contextlib import contextmanager
from itertools import groupby

from transcript.revisions import Cue, CueRef, Revision
from transcript.timing import CueInterval


@contextmanager
def transaction(db: sqlite3.Connection, *, write: bool = False):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize_transcripts(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS transcript_revisions (
            track TEXT NOT NULL,
            revision TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            previous TEXT,
            PRIMARY KEY (track, revision),
            UNIQUE (track, sequence),
            FOREIGN KEY (track, previous) REFERENCES transcript_revisions (track, revision)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS transcript_cues (
            track TEXT NOT NULL,
            revision TEXT NOT NULL,
            cue_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            start_ms TEXT NOT NULL,
            end_ms TEXT NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (track, revision, cue_id),
            UNIQUE (track, revision, ordinal),
            FOREIGN KEY (track, revision) REFERENCES transcript_revisions (track, revision)
        )
    ''')


def latest_revision_id(db: sqlite3.Connection, track: str) -> str | None:
    row = db.execute('''
        SELECT revision FROM transcript_revisions WHERE track = ?
        ORDER BY sequence DESC LIMIT 1
    ''', (track,)).fetchone()
    return row[0] if row else None


def insert_revision(db: sqlite3.Connection, revision: Revision) -> None:
    db.execute('''
        INSERT INTO transcript_revisions (track, revision, sequence, previous)
        SELECT ?, ?, COALESCE(MAX(sequence), 0) + 1, ?
        FROM transcript_revisions WHERE track = ?
    ''', (revision.track, revision.revision, revision.previous, revision.track))
    # Decimal text preserves the full integer without SQLite numeric coercion.
    db.executemany('''
        INSERT INTO transcript_cues (track, revision, cue_id, ordinal, start_ms, end_ms, text)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        (revision.track, revision.revision, cue.ref.cue_id, cue.ordinal,
         str(cue.interval.start_ms), str(cue.interval.end_ms), cue.text)
        for cue in revision.in_original_order()
    ))


_REVISION_ROWS = '''
    SELECT r.revision, r.previous, c.cue_id, c.ordinal, c.start_ms, c.end_ms, c.text
    FROM transcript_revisions AS r
    LEFT JOIN transcript_cues AS c ON c.track = r.track AND c.revision = r.revision
    WHERE r.track = ?
'''


def _decode_revisions(track: str, rows) -> tuple[Revision, ...]:
    revisions = []
    for (revision, previous), cue_rows in groupby(rows, key=lambda row: row[:2]):
        cues = tuple(
            Cue(CueRef(track, revision, cue_id), ordinal, CueInterval(int(start), int(end)), text)
            for _, _, cue_id, ordinal, start, end, text in cue_rows
            if cue_id is not None
        )
        revisions.append(Revision(track, revision, previous, cues))
    return tuple(revisions)


def load_revision(db: sqlite3.Connection, track: str, revision: str) -> Revision | None:
    rows = db.execute(_REVISION_ROWS + ' AND r.revision = ? ORDER BY c.ordinal', (track, revision))
    return next(iter(_decode_revisions(track, rows)), None)


def load_track_revisions(db: sqlite3.Connection, track: str) -> tuple[Revision, ...]:
    rows = db.execute(_REVISION_ROWS + ' ORDER BY r.sequence, c.ordinal', (track,))
    return _decode_revisions(track, rows)
