import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from transcript.revisions import Cue, CueRef, Revision, validate_identifier
from transcript.storage import insert_revision, latest_revision_id, transaction
from transcript.timing import validate_interval


class ImportRejected(ValueError):
    pass


@dataclass(frozen=True)
class CueInput:
    cue_id: str
    start_ms: int
    end_ms: int
    text: str


def import_revision(
    db: sqlite3.Connection, track: str, revision: str, entries: Iterable[CueInput]
) -> Revision:
    cues = []
    seen = set()
    try:
        validate_identifier(track, '音轨号')
        validate_identifier(revision, '版号')
        for ordinal, entry in enumerate(entries, 1):
            if not isinstance(entry, CueInput):
                raise ValueError('字幕条目必须为 CueInput')
            validate_identifier(entry.cue_id, '出现号')
            if entry.cue_id in seen:
                raise ValueError(f'出现号重复：{entry.cue_id}')
            if not isinstance(entry.text, str):
                raise ValueError('字幕文字必须为字符串')
            interval = validate_interval(entry.start_ms, entry.end_ms)
            seen.add(entry.cue_id)
            cues.append(Cue(CueRef(track, revision, entry.cue_id), ordinal, interval, entry.text))
    except ValueError as error:
        raise ImportRejected(str(error)) from error

    with transaction(db, write=True):
        if db.execute('SELECT 1 FROM transcript_revisions WHERE track = ? AND revision = ?',
                      (track, revision)).fetchone():
            raise ImportRejected('该音轨已使用此版号')
        result = Revision(track, revision, latest_revision_id(db, track), tuple(cues))
        insert_revision(db, result)
    return result
