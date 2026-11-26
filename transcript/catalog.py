import sqlite3

from transcript.revisions import Cue, CueRef, Revision
from transcript.storage import load_revision, load_track_revisions


def get_revision(db: sqlite3.Connection, track: str, revision: str) -> Revision | None:
    return load_revision(db, track, revision)


def get_cue(db: sqlite3.Connection, ref: CueRef) -> Cue | None:
    revision = get_revision(db, ref.track, ref.revision)
    return revision.find_cue(ref.cue_id) if revision else None


def are_adjacent(db: sqlite3.Connection, track: str, old: str, new: str) -> bool:
    row = db.execute('''
        SELECT 1 FROM transcript_revisions WHERE track = ? AND revision = ? AND previous = ?
    ''', (track, new, old)).fetchone()
    return row is not None


def get_revision_chain(db: sqlite3.Connection, track: str) -> tuple[Revision, ...]:
    return load_track_revisions(db, track)
