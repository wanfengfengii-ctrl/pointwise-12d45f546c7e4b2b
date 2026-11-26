from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from review.eligibility import NotePlacement
from transcript.revisions import CueRef, Revision
from transcript.timing import CueInterval


@dataclass(frozen=True)
class FrozenNote:
    note_id: int
    source: CueRef
    text: str


@dataclass(frozen=True)
class ProofRow:
    cue_id: str
    ordinal: int
    interval: CueInterval
    text: str
    notes: tuple[FrozenNote, ...]


@dataclass(frozen=True)
class ProofSnapshot:
    round_id: str
    track: str
    revision: str
    rows: tuple[ProofRow, ...]


def assemble_proof(round_id: str, revision: Revision, placements: Iterable[NotePlacement]) -> ProofSnapshot:
    cues = revision.in_original_order()
    known = {cue.ref for cue in cues}
    by_destination = defaultdict(list)
    for placement in placements:
        if len(placement.destinations) != 1 or placement.destinations[0] not in known:
            raise ValueError('发行批注必须指向当前稿的唯一出现')
        note = placement.note
        by_destination[placement.destinations[0]].append(FrozenNote(note.note_id, note.source, note.text))
    rows = tuple(ProofRow(cue.ref.cue_id, cue.ordinal, cue.interval, cue.text,
                          tuple(by_destination[cue.ref])) for cue in cues)
    return ProofSnapshot(round_id, revision.track, revision.revision, rows)
