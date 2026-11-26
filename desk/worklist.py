import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey
from comparison.views import PairView, build_pair_view
from review.eligibility import assess_round, eligible_choices
from review.history import ReviewChoice, ReviewRound, list_confirmations, load_review_round
from review.notes import PronunciationNote, list_revision_notes
from transcript.catalog import get_revision_chain
from transcript.revisions import CueRef, Revision


@dataclass(frozen=True)
class DeskContext:
    review_round: ReviewRound
    comparison: PairView
    notes: dict[CueRef, list[PronunciationNote]]
    confirmations: tuple[ReviewChoice, ...]
    options: tuple[CandidateEdge, ...]
    current: Revision
    reason: str


@dataclass(frozen=True)
class RoundOverview:
    review_round: ReviewRound
    chain: tuple[Revision, ...]


def load_overview(db: sqlite3.Connection, round_id: str) -> RoundOverview | None:
    review_round = load_review_round(db, round_id)
    if review_round is None:
        return None
    return RoundOverview(review_round, get_revision_chain(db, review_round.track))


def load_desk_context(db: sqlite3.Connection, round_id: str, old: str, new: str) -> DeskContext | None:
    review_round = load_review_round(db, round_id)
    if review_round is None:
        return None
    track = review_round.track
    key = PairKey(track, old, new)
    comparison = build_pair_view(db, key)
    if comparison is None:
        return None

    notes = defaultdict(list)
    for revision in (old, new):
        for note in list_revision_notes(db, track, revision):
            notes[note.source].append(note)
    assessment = assess_round(db, round_id)
    return DeskContext(
        review_round, comparison, dict(notes), list_confirmations(db, round_id),
        eligible_choices(assessment, key), assessment.current, assessment.reason,
    )
