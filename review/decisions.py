import sqlite3
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, load_pair_set
from review.eligibility import assess_round, eligible_choices
from review.history import ReviewChoice, append_confirmation, list_confirmations, load_review_round
from transcript.storage import transaction


@dataclass(frozen=True)
class ConfirmationOutcome:
    status: str
    choice: ReviewChoice
    confirmations: tuple[ReviewChoice, ...]
    options: tuple[CandidateEdge, ...]


def confirm_choice(db: sqlite3.Connection, choice: ReviewChoice) -> ConfirmationOutcome:
    with transaction(db, write=True):
        review_round = load_review_round(db, choice.round_id)
        if review_round is None or review_round.track != choice.pair.track:
            return ConfirmationOutcome('unavailable', choice, (), ())
        material = load_pair_set(db, choice.pair)
        if material is None or choice.edge not in material.edges:
            return ConfirmationOutcome('unavailable', choice, (), ())

        assessment = assess_round(db, choice.round_id)
        options = eligible_choices(assessment, choice.pair)
        if choice.edge not in options:
            return ConfirmationOutcome('pending', choice, list_confirmations(db, choice.round_id), options)

        confirmations = list_confirmations(db, choice.round_id)
        if choice not in confirmations:
            append_confirmation(db, choice)
            confirmations = (*confirmations, choice)
            options = eligible_choices(assess_round(db, choice.round_id), choice.pair)
        return ConfirmationOutcome('confirmed', choice, confirmations, options)
