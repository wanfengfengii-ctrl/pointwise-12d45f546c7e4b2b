import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from comparison.evidence import EditorialEvidence
from comparison.intake import register_pair
from comparison.pairs import PairKey, load_pair_set
from correction.forms import EDGE_SEP
from correction.service import CorrectionApproval, CorrectionRequest, preview_correction
from desk.http import connect_database, initialize_database, serve
from release.playback import read_proof
from release.publish import publish_proof
from review.decisions import confirm_choice
from review.history import ReviewChoice, list_confirmation_instances, register_review_round
from review.notes import record_note
from samples.browser import (
    Browser,
    approval_form,
    choice_form,
    correction_form,
    running_desk,
)
from transcript.importer import CueInput, import_revision
from transcript.revisions import CueRef

TRACK = "dock-correction"
PAIR = PairKey(TRACK, "r1", "r2")
ORIGINAL = (("A", "X"), ("B", "Y"), ("C", "Z"), ("D", "W"))
EDGES = ORIGINAL + (("A", "Y"), ("B", "X"), ("B", "Z"), ("C", "W"), ("D", "Y"))
NOTE = "「泊」读 bó"
REASON = "两轮校对共用了一条误录字幕对应"


def expect(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}：预期 {expected!r}，实得 {actual!r}")


def edge_token(source, target):
    return f"{source}{EDGE_SEP}{target}"


def seed(db, *, compatible_late=False):
    """在已初始化的空库导入勘误前的材料，返回 R1 的原发行号。"""
    for round_id in ("R1", "R2"):
        register_review_round(db, round_id, TRACK)
    for revision, cue_ids in ((PAIR.old, "ABCD"), (PAIR.new, "XYZW")):
        cues = [CueInput(cue_id, i * 500, i * 500 + 300, "船停在这里。")
                for i, cue_id in enumerate(cue_ids)]
        import_revision(db, TRACK, revision, cues)
    record_note(db, CueRef(TRACK, PAIR.old, "B"), NOTE)
    register_pair(db, PAIR, [EditorialEvidence(PAIR.edge(source, target), f"编辑对照 {source}→{target}")
                             for source, target in EDGES])
    second = (("A", "X"), ("C", "Z"))
    if not compatible_late:
        second += (("D", "W"),)
    for round_id, edges in (("R1", ORIGINAL), ("R2", second)):
        for source, target in edges:
            result = confirm_choice(db, ReviewChoice(round_id, PAIR, PAIR.edge(source, target)))
            expect(result.status, "confirmed", f"{round_id} {source}→{target}")
    result = publish_proof(db, "R1", PAIR.new)
    expect(result.status, "published", "R1 原发行")
    return result.number


def prepare(path, *, compatible_late=False):
    initialize_database(path)
    with connect_database(path) as db:
        return seed(db, compatible_late=compatible_late)


def exercise(editor, reviewer, issue, *, compatible_late):
    subtitles_url = f"/proofs/{issue}/subtitles"
    print_url = f"/proofs/{issue}/print"
    original = editor.visit(subtitles_url)
    printed = editor.visit(print_url)
    expect((original.status, printed.status), (200, 200), "原发行领取")
    note_positions = [(row["cue_id"], note["source"])
                      for row in original.json()["rows"] for note in row["notes"]]
    expect(note_positions, [("Y", {"track": TRACK, "revision": PAIR.old, "cue_id": "B"})],
           "原字幕备注位置和出处")
    if f"原出处 {TRACK} / {PAIR.old} / B" not in printed.body:
        raise AssertionError("原打印校样缺少 B 的出处")
    source, target = ("D", "W") if compatible_late else ("B", "Y")
    old_page = reviewer.open_pair("R2", PAIR.old, PAIR.new)
    expect(old_page.status, 200, "打开 R2 校对页")
    reply = reviewer.submit(choice_form(old_page.body, source), target)
    expect(reply.status, 200, "使用原表单补签")
    expect(editor.visit(subtitles_url), original, "补签后原字幕")
    expect(editor.visit(print_url), printed, "补签后原打印校样")
    return {"issue": issue, "original_note_target": "Y", "late_R2": [source, target]}


def verify():
    with TemporaryDirectory(prefix="east-bridge-correction-") as directory:
        for label, compatible in (("conflicting", False), ("compatible", True)):
            path = Path(directory) / f"{label}.sqlite3"
            issue = prepare(path, compatible_late=compatible)
            with running_desk(path) as origin:
                result = exercise(Browser(origin), Browser(origin), issue, compatible_late=compatible)
            print(json.dumps(result, ensure_ascii=False))
        _verify_minimal_plans(Path(directory) / "plans.sqlite3")
        _verify_double_window(Path(directory) / "windows.sqlite3", conflicting=True)
        _verify_double_window(Path(directory) / "windows-compatible.sqlite3", conflicting=False)
        _verify_resign(Path(directory) / "resign.sqlite3")
        _verify_web_correction(Path(directory) / "web.sqlite3")


def _request(withdraw, keep=()):
    return CorrectionRequest(
        PAIR, REASON,
        frozenset(PAIR.edge(source, target) for source, target in withdraw),
        frozenset(PAIR.edge(source, target) for source, target in keep),
    )


def _approve_from_preview(db, request, preview):
    approval = CorrectionApproval(
        request,
        {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
         for plan in preview.plans},
        {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
         for plan in preview.plans},
    )
    from correction.service import approve_correction
    return approve_correction(db, approval)


def _plan_map(preview):
    return {plan.round_id: plan for plan in preview.plans}


def _edge_names(instances):
    return sorted((item.choice.edge.source.cue_id, item.choice.edge.target.cue_id)
                  for item in instances)


def _verify_minimal_plans(path):
    """两份新样例库分别撤 BY；逐项加回任一拟撤确认都使该轮无解；必保冲突保留输入。"""
    from correction.planning import is_minimal
    from correction.service import preview_correction
    from transcript.catalog import get_revision

    prepare(path)
    with connect_database(path) as db:
        sources = tuple(cue.ref for cue in get_revision(db, TRACK, PAIR.old).in_original_order())
        # 场景 1a：保留 CZ、DW，R1 撤 AX、BY。
        preview = preview_correction(db, _request([("B", "Y")], [("C", "Z"), ("D", "W")])).preview
        expect(preview.feasible, True, "1a 可预览")
        r1 = _plan_map(preview)["R1"]
        expect(_edge_names(r1.revoke_instances), [("A", "X"), ("B", "Y")], "1a R1 拟撤")
        expect(_edge_names(r1.keep_instances), [("C", "Z"), ("D", "W")], "1a R1 保留")
        for plan in preview.plans:
            expect(is_minimal(sources, preview.material_edges, plan), True, "1a 极小方案")
        # 场景 1b：AX 必保，R1 撤 BY、CZ、DW。
        preview_b = preview_correction(db, _request([("B", "Y")], [("A", "X")])).preview
        r1_b = _plan_map(preview_b)["R1"]
        expect(_edge_names(r1_b.revoke_instances), [("B", "Y"), ("C", "Z"), ("D", "W")],
               "1b R1 拟撤")
        expect(is_minimal(sources, preview_b.material_edges, r1_b), True, "1b 极小方案")
        # 同时必保 AX、CZ 且撤 BY：冲突并保留输入。
        conflict = preview_correction(db, _request([("B", "Y")], [("A", "X"), ("C", "Z")])).preview
        expect(conflict.feasible, False, "必保冲突不可批准")
        expect(bool(conflict.conflicts), True, "冲突页面给出原因")
        # 预览不落账。
        expect(len(list_confirmation_instances(db, "R1")), 4, "预览不改正式确认")


def _verify_double_window(path, *, conflicting):
    """双窗口交错：冲突补签退回旧批准；兼容补签保留原批准。"""
    from correction.service import approve_correction, preview_correction

    prepare(path, compatible_late=not conflicting)
    with connect_database(path) as db:
        request = _request([("B", "Y")], [("C", "Z")])
        preview = preview_correction(db, request).preview
        r2 = _plan_map(preview)["R2"]
        expect(_edge_names(r2.revoke_instances), [("A", "X")], "R2 方案仅撤 AX")
        approval = CorrectionApproval(
            request,
            {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
             for plan in preview.plans},
            {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
             for plan in preview.plans},
        )
        # 第二个窗口补签。
        late = ("B", "Y") if conflicting else ("D", "W")
        signed = confirm_choice(db, ReviewChoice("R2", PAIR, PAIR.edge(*late)))
        expect(signed.status, "confirmed", "第二窗口补签")
        outcome = approve_correction(db, approval)
        if conflicting:
            expect(outcome.status, "stale", "冲突补签退回旧批准")
            # 原账不动：R2 仍持有刚补签的 BY。
            held = {item.choice.edge for item in list_confirmation_instances(db, "R2")}
            expect(PAIR.edge(*late) in held, True, "退回时补签确认保留")
            fresh = preview_correction(db, request).preview
            expect(fresh.feasible, True, "取得更新预览")
            applied = _approve_from_preview(db, request, fresh)
            expect(applied.status, "applied", "重新明确批准后生效")
        else:
            expect(outcome.status, "applied", "兼容补签保留原批准")
            held = {item.choice.edge for item in list_confirmation_instances(db, "R2")}
            expect(PAIR.edge("D", "W") in held, True, "兼容补签的 DW 保留")
        # 旧校对表单不能再确认已撤的 BY。
        blocked = confirm_choice(db, ReviewChoice("R1", PAIR, PAIR.edge("B", "Y")))
        expect(blocked.status, "unavailable", "已撤候选不能在旧表单选回")
        # 两轮都须仍有完整对应并可发行。
        for round_id in ("R1", "R2"):
            published = publish_proof(db, round_id, PAIR.new)
            expect(published.status, "published", f"{round_id} 勘误后新发行")
        active = load_pair_set(db, PAIR)
        expect(PAIR.edge("B", "Y") in active.edges, False, "BY 已离开有效候选")


def _verify_resign(path):
    """同边重签：旧批准不能撤掉重新确认的新实例。"""
    from correction.service import approve_correction, preview_correction

    initialize_database(path)
    small_pair = PairKey(TRACK, "r1", "r2")
    small_edges = [("A", "X"), ("A", "Z"), ("B", "Y"), ("B", "X"),
                   ("C", "Z"), ("C", "X"), ("C", "Y")]
    with connect_database(path) as db:
        register_review_round(db, "R", TRACK)
        import_revision(db, TRACK, "r1", [CueInput(c, i * 100, i * 100 + 50, c)
                                          for i, c in enumerate("ABC")])
        import_revision(db, TRACK, "r2", [CueInput(c, i * 100, i * 100 + 50, c)
                                          for i, c in enumerate("XYZW")])
        register_pair(db, small_pair, [
            EditorialEvidence(small_pair.edge(s, t), f"依据 {s}→{t}") for s, t in small_edges])
        for source, target in (("A", "X"), ("B", "Y")):
            expect(confirm_choice(db, ReviewChoice("R", small_pair, small_pair.edge(source, target))).status,
                   "confirmed", "样例初始确认")
        first_request = _request([("B", "Y")])
        first_preview = preview_correction(db, first_request).preview
        expect(_edge_names(first_preview.plans[0].revoke_instances),
               [("A", "X"), ("B", "Y")], "第一张预览拟撤 AX、BY")
        first_approval = CorrectionApproval(
            first_request,
            {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
             for plan in first_preview.plans},
            {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
             for plan in first_preview.plans},
        )
        # 另一编辑先勘误撤 CZ，该次仅撤确认 AX。
        second_request = _request([("C", "Z")], [("B", "Y")])
        second_preview = preview_correction(db, second_request).preview
        expect(_edge_names(second_preview.plans[0].revoke_instances), [("A", "X")],
               "第二次勘误仅撤 AX")
        second_outcome = _approve_from_preview(db, second_request, second_preview)
        expect(second_outcome.status, "applied", "第二次勘误落账")
        # 补录 CW 后按原校对入口重新确认 AX（新实例）。
        register_pair(db, small_pair, [EditorialEvidence(small_pair.edge("C", "W"), "补录 CW")])
        resign = confirm_choice(db, ReviewChoice("R", small_pair, small_pair.edge("A", "X")))
        expect(resign.status, "confirmed", "同边重新确认")
        # 第一张预览所见的 AX 实例已撤，旧批准不能再撤新实例。
        stale = approve_correction(db, first_approval)
        expect(stale.status, "stale", "旧批准被退回")
        current = {item.choice.edge for item in list_confirmation_instances(db, "R")}
        expect(small_pair.edge("A", "X") in current, True, "重新确认的 AX 保留")
        expect(small_pair.edge("B", "Y") in current, True, "未批准的 BY 保留")
        active = load_pair_set(db, small_pair)
        expect(small_pair.edge("C", "Z") in active.edges, False, "CZ 保持已撤")


def _web_correction_flow(browser, issue):
    """网页勘误：勾选、原因、预览、调整重预览、批准、新旧发行领取，返回新发行号。"""
    page = browser.visit(f"/correction?round=R1&old={PAIR.old}&new={PAIR.new}")
    expect(page.status, 200, "打开勘误页")
    form = correction_form(page.body)
    # 调整前先预览一次不同选择，确认可以调整后重新预览。
    first = dict(form.fields)
    first["reason"] = REASON
    first["withdraw"] = [edge_token("B", "Y")]
    first_preview = browser.post_fields("/correction/preview", first)
    expect(first_preview.status, 200, "首次预览")
    expect('data-conflict="1"' in first_preview.body, False, "首次预览无冲突")
    adjusted = dict(form.fields)
    adjusted["reason"] = REASON
    adjusted["withdraw"] = [edge_token("B", "Y")]
    adjusted["keep"] = [edge_token("C", "Z"), edge_token("D", "W")]
    second_preview = browser.post_fields("/correction/preview", adjusted)
    expect('data-status="preview"' in second_preview.body, True, "调整后重新预览")
    approval = approval_form(second_preview.body)
    applied = browser.post_fields("/correction/approve", approval.fields)
    expect(applied.status, 200, "网页批准生效")
    expect('data-status="applied"' in applied.body, True, "批准结果页")
    # 新旧发行都能领取字幕和打印校样。
    old_subtitles = browser.visit(f"/proofs/{issue}/subtitles")
    old_print = browser.visit(f"/proofs/{issue}/print")
    expect((old_subtitles.status, old_print.status), (200, 200), "原号两种领取")
    old_data = old_subtitles.json()
    expect([row["cue_id"] for row in old_data["rows"]], ["X", "Y", "Z", "W"], "原号字幕")
    expect([note["source"]["cue_id"] for row in old_data["rows"] for note in row["notes"]],
           ["B"], "原号备注仍在")
    issued = browser.publish("R1")
    match = re.search(r'data-proof="([0-9]+)"', issued.body)
    new_number = int(match.group(1))
    new_subtitles = browser.visit(f"/proofs/{new_number}/subtitles")
    new_print = browser.visit(f"/proofs/{new_number}/print")
    expect((new_subtitles.status, new_print.status), (200, 200), "新号两种领取")
    note_rows = [(row["cue_id"], note["source"])
                 for row in new_subtitles.json()["rows"] for note in row["notes"]]
    expect(note_rows, [("X", {"track": TRACK, "revision": PAIR.old, "cue_id": "B"})],
           "新发行 B 的备注落到 X，出处保留")
    expect(f"原出处 {TRACK} / {PAIR.old} / B" in new_print.body, True, "新打印校样出处")
    return new_number


def _verify_web_correction(path):
    issue = prepare(path)
    with running_desk(path) as origin:
        _web_correction_flow(Browser(origin), issue)


def demo():
    with TemporaryDirectory(prefix="east-bridge-correction-demo-") as directory:
        path = Path(directory) / "exhibition.sqlite3"
        issue = prepare(path)
        with running_desk(path) as origin:
            new_number = _web_correction_flow(Browser(origin), issue)
        with connect_database(path) as db:
            proof = read_proof(db, issue)
        evidence = {
            "case_id": "correction-web",
            "original_issue": issue,
            "new_issue": new_number,
            "original_revision": proof.revision,
            "track": TRACK,
            "withdrawn": ["B→Y"],
            "note_placement_before": "Y",
            "note_placement_after": "X",
            "note_source": f"{TRACK} / {PAIR.old} / B",
        }
        print("POINTWISE_SCENARIO " + json.dumps(evidence, ensure_ascii=False, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description="东桥字幕校样勘误样例")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify", help="核对勘误前后的发行、双窗口交错与同边重签")
    commands.add_parser("demo", help="演示一次网页勘误和新旧发行的实际领取")
    server = commands.add_parser("serve", help="开启装有勘误样例的工作台")
    server.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "verify":
        verify()
        return
    if args.command == "demo":
        demo()
        return
    with TemporaryDirectory(prefix="east-bridge-correction-") as directory:
        path = Path(directory) / "exhibition.sqlite3"
        prepare(path)
        try:
            serve(path, args.port)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
