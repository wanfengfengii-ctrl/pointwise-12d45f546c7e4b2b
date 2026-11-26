from collections import deque
from collections.abc import Iterable

from comparison.pairs import CandidateEdge
from transcript.revisions import CueRef


def _augment(source: CueRef, options, owners, assignments) -> bool:
    queue = deque([source])
    seen_sources = {source}
    predecessor = {}
    while queue:
        current = queue.popleft()
        for target in options[current]:
            if target in predecessor:
                continue
            predecessor[target] = current
            owner = owners.get(target)
            if owner is None:
                while target is not None:
                    step = predecessor[target]
                    previous = assignments.get(step)
                    assignments[step] = target
                    owners[target] = step
                    target = previous
                return True
            if owner not in seen_sources:
                seen_sources.add(owner)
                queue.append(owner)
    return False


def has_full_matching(
    sources: Iterable[CueRef], edges: Iterable[CandidateEdge], required: Iterable[CandidateEdge] = ()
) -> bool:
    options = {source: [] for source in sources}
    edges = set(edges)
    for edge in sorted(edges, key=lambda item: (item.source.cue_id, item.target.cue_id)):
        if edge.source in options:
            options[edge.source].append(edge.target)

    fixed_sources = set()
    fixed_targets = set()
    for edge in set(required):
        if edge not in edges or edge.source not in options:
            return False
        if edge.source in fixed_sources or edge.target in fixed_targets:
            return False
        fixed_sources.add(edge.source)
        fixed_targets.add(edge.target)

    remaining = {
        source: tuple(target for target in targets if target not in fixed_targets)
        for source, targets in options.items() if source not in fixed_sources
    }
    owners = {}
    assignments = {}
    for source in remaining:
        if not _augment(source, remaining, owners, assignments):
            return False
    return True


def supported_edges(
    sources: Iterable[CueRef], edges: Iterable[CandidateEdge], required: Iterable[CandidateEdge] = ()
) -> tuple[CandidateEdge, ...]:
    sources = tuple(sources)
    edges = tuple(edges)
    required = tuple(required)
    return tuple(edge for edge in edges if has_full_matching(sources, edges, (*required, edge)))
