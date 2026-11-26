import sqlite3
from dataclasses import dataclass

from release.archive import store_proof
from release.sheet import assemble_proof
from review.eligibility import NotePlacement, assess_round, resolve_note_destinations
from transcript.storage import transaction


@dataclass(frozen=True)
class PublishOutcome:
    status: str
    number: int | None = None
    reason: str = ''
    placements: tuple[NotePlacement, ...] = ()


def publish_proof(db: sqlite3.Connection, round_id: str, revision: str) -> PublishOutcome:
    with transaction(db, write=True):
        assessment = assess_round(db, round_id)
        current = assessment.current
        if current is None or current.revision != revision:
            return PublishOutcome('unavailable', reason='current_revision_required')
        if not assessment.feasible:
            return PublishOutcome('pending', reason=assessment.reason)
        placements = resolve_note_destinations(db, assessment)
        if any(len(placement.destinations) != 1 for placement in placements):
            return PublishOutcome('pending', reason='ambiguous_notes', placements=placements)
        proof = assemble_proof(round_id, current, placements)
        return PublishOutcome('published', number=store_proof(db, proof), placements=placements)
