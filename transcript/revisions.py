from dataclasses import dataclass

from transcript.timing import CueInterval


def validate_identifier(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label}必须是非空标识')
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f'{label}含有控制字符')


@dataclass(frozen=True)
class CueRef:
    track: str
    revision: str
    cue_id: str


@dataclass(frozen=True)
class Cue:
    ref: CueRef
    ordinal: int
    interval: CueInterval
    text: str


@dataclass(frozen=True)
class Revision:
    track: str
    revision: str
    previous: str | None
    cues: tuple[Cue, ...]

    def find_cue(self, cue_id: str) -> Cue | None:
        return next((cue for cue in self.cues if cue.ref.cue_id == cue_id), None)

    def in_original_order(self) -> tuple[Cue, ...]:
        return self.cues
