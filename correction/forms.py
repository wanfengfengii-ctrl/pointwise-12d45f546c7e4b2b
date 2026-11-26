"""勘误表单解析：预览请求与带实例绑定的批准请求。"""
from urllib.parse import parse_qs

from comparison.pairs import PairKey
from correction.service import CorrectionApproval, CorrectionRequest
from desk.choice_form import ChoiceFormError
from transcript.revisions import validate_identifier

# 多值字段内部的出现号分隔符；控制字符，正常标识无法包含。
EDGE_SEP = '\x1f'
MAX_FORM_LENGTH = 65536
MAX_REASON_LENGTH = 2000
MAX_FIELD_COUNT = 400


def _all_fields(encoded: str) -> dict[str, list[str]]:
    try:
        fields = parse_qs(encoded, keep_blank_values=True, strict_parsing=True,
                          encoding='utf-8', errors='strict', max_num_fields=MAX_FIELD_COUNT)
    except ValueError as error:
        raise ChoiceFormError(str(error)) from error
    if len(encoded.encode('utf-8')) > MAX_FORM_LENGTH:
        raise ChoiceFormError('表单长度无效')
    return fields


def _identifier(fields: dict[str, list[str]], name: str) -> str:
    values = fields.get(name, [])
    if len(values) != 1:
        raise ChoiceFormError(f'{name} 字段缺失或重复')
    value = values[0]
    validate_identifier(value, name)
    return value


def _reason(fields: dict[str, list[str]]) -> str:
    values = fields.get('reason', [])
    if len(values) != 1:
        raise ChoiceFormError('勘误原因字段缺失或重复')
    reason = values[0].strip()
    if not reason:
        raise ChoiceFormError('勘误原因不能为空')
    if len(reason) > MAX_REASON_LENGTH:
        raise ChoiceFormError('勘误原因过长')
    if any(ord(char) < 32 or ord(char) == 127 for char in reason):
        raise ChoiceFormError('勘误原因含有控制字符')
    return reason


def _edge_tokens(fields: dict[str, list[str]], name: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    for raw in fields.get(name, []):
        if not raw:
            continue
        parts = raw.split(EDGE_SEP)
        if len(parts) != 2:
            raise ChoiceFormError(f'{name} 候选编码无效')
        source, target = parts
        validate_identifier(source, '原出现号')
        validate_identifier(target, '替代出现号')
        tokens.append((source, target))
    return tokens


def parse_correction_form(encoded: str) -> CorrectionRequest:
    fields = _all_fields(encoded)
    track = _identifier(fields, 'track')
    old = _identifier(fields, 'old')
    new = _identifier(fields, 'new')
    reason = _reason(fields)
    key = PairKey(track, old, new)
    withdrawn_raw = _edge_tokens(fields, 'withdraw')
    kept_raw = _edge_tokens(fields, 'keep')
    if not withdrawn_raw:
        raise ChoiceFormError('至少选择一条待撤候选')
    withdrawn_set = set(withdrawn_raw)
    kept_set = set(kept_raw)
    if len(withdrawn_set) != len(withdrawn_raw):
        raise ChoiceFormError('待撤候选重复')
    if len(kept_set) != len(kept_raw):
        raise ChoiceFormError('必保确认重复')
    overlap = withdrawn_set & kept_set
    if overlap:
        raise ChoiceFormError('同一条候选不能同时待撤和必保')
    return CorrectionRequest(
        key, reason,
        frozenset(key.edge(source, target) for source, target in withdrawn_set),
        frozenset(key.edge(source, target) for source, target in kept_set),
    )


def _sequence_fields(fields: dict[str, list[str]], name: str) -> dict[str, tuple[int, ...]]:
    result: dict[str, list[int]] = {}
    for raw in fields.get(name, []):
        if not raw:
            continue
        parts = raw.split(EDGE_SEP)
        if len(parts) != 2:
            raise ChoiceFormError(f'{name} 实例编码无效')
        round_id, sequence_text = parts
        validate_identifier(round_id, '校对轮')
        try:
            sequence = int(sequence_text)
        except ValueError as error:
            raise ChoiceFormError(f'{name} 实例序号无效') from error
        if not 0 < sequence < 2**63:
            raise ChoiceFormError(f'{name} 实例序号超出范围')
        result.setdefault(round_id, []).append(sequence)
    return {round_id: tuple(sorted(set(sequences))) for round_id, sequences in result.items()}


def parse_approval_form(encoded: str) -> CorrectionApproval:
    request = parse_correction_form(encoded)
    fields = _all_fields(encoded)
    if fields.get('approved', []) != ['1']:
        raise ChoiceFormError('缺少明确批准标记')
    rounds = fields.get('round', [])
    if not rounds or len(rounds) != len(set(rounds)):
        raise ChoiceFormError('批准表单缺少逐轮覆盖标记或轮次重复')
    for round_id in rounds:
        validate_identifier(round_id, '校对轮')
    covered = set(rounds)
    revoked = _sequence_fields(fields, 'revoke_instance')
    kept = _sequence_fields(fields, 'keep_instance')
    # 逐轮覆盖以显式 round 标记为准；撤销零项的轮次在序列字段中缺席也属正常。
    for name, mapping in (('revoke_instance', revoked), ('keep_instance', kept)):
        unknown = set(mapping) - covered
        if unknown:
            raise ChoiceFormError(f'{name} 含有未覆盖的校对轮')
    for round_id in covered:
        revoked.setdefault(round_id, ())
        kept.setdefault(round_id, ())
    return CorrectionApproval(request, revoked, kept)
