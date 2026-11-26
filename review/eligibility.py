import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey, load_pair_set
from review.history import list_confirmations, load_review_round
from review.matching import has_full_matching, supported_edges
from review.notes import PronunciationNote, list_chain_notes
from transcript.catalog import get_revision_chain
from transcript.revisions import CueRef, Revision


@dataclass(frozen=True)
class RoundEligibility:
    chain: tuple[Revision, ...]
    supported: dict[PairKey, tuple[CandidateEdge, ...]]
    reason: str

    @property
    def current(self) -> Revision | None:
        return self.chain[-1] if self.chain else None

    @property
    def feasible(self) -> bool:
        return self.reason == 'ready'


@dataclass(frozen=True)
class NotePlacement:
    note: PronunciationNote
    destinations: tuple[CueRef, ...]


def assess_round(db: sqlite3.Connection, round_id: str) -> RoundEligibility:
    review_round = load_review_round(db, round_id)
    if review_round is None:
        return RoundEligibility((), {}, 'unknown_round')
    chain = get_revision_chain(db, review_round.track)
    if not chain:
        return RoundEligibility((), {}, 'no_revision')

    required = defaultdict(list)
    for choice in list_confirmations(db, round_id):
        required[choice.pair].append(choice.edge)

    supported = {}
    for old, new in zip(chain, chain[1:]):
        key = PairKey(review_round.track, old.revision, new.revision)
        pair = load_pair_set(db, key)
        if pair is None:
            return RoundEligibility(chain, {}, 'missing_pair')
        sources = tuple(cue.ref for cue in old.in_original_order())
        fixed = required.pop(key, ())
        if not has_full_matching(sources, pair.edges, fixed):
            return RoundEligibility(chain, {}, 'no_full_matching')
        supported[key] = supported_edges(sources, pair.edges, fixed)
    if required:
        return RoundEligibility(chain, {}, 'inconsistent_history')
    return RoundEligibility(chain, supported, 'ready')


def eligible_choices(assessment: RoundEligibility, pair: PairKey) -> tuple[CandidateEdge, ...]:
    return assessment.supported.get(pair, ())


def resolve_note_destinations(db: sqlite3.Connection, assessment: RoundEligibility) -> tuple[NotePlacement, ...]:
    if not assessment.feasible:
        raise ValueError('校对轮没有完整对应')
    chain = assessment.chain
    current_cues = assessment.current.in_original_order()
    index = {revision.revision: position for position, revision in enumerate(chain)}
    layers = []
    for edges in assessment.supported.values():
        by_source = defaultdict(set)
        for edge in edges:
            by_source[edge.source].add(edge.target)
        layers.append(by_source)

    placements = []
    for note in list_chain_notes(db, chain):
        reachable = {note.source}
        # Each layer has its own complete matching. Along one note's path,
        # a supported edge in a layer can be combined with the next layer's witness.
        for layer in layers[index[note.source.revision]:]:
            reachable = {target for source in reachable for target in layer.get(source, ())}
        destinations = tuple(cue.ref for cue in current_cues if cue.ref in reachable)
        placements.append(NotePlacement(note, destinations))
    return tuple(placements)
