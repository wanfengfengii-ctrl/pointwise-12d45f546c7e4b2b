from dataclasses import dataclass


class InvalidInterval(ValueError):
    pass


@dataclass(frozen=True)
class CueInterval:
    start_ms: int
    end_ms: int


def validate_interval(start_ms: int, end_ms: int) -> CueInterval:
    if type(start_ms) is not int or type(end_ms) is not int:
        raise InvalidInterval('字幕时间必须使用整数毫秒')
    if end_ms < start_ms:
        raise InvalidInterval('字幕结束毫秒早于起点')
    return CueInterval(start_ms, end_ms)
