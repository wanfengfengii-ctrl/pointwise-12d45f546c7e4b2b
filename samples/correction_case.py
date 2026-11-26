import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from comparison.evidence import EditorialEvidence
from comparison.intake import register_pair
from comparison.pairs import PairKey
from desk.http import connect_database, initialize_database, serve
from release.publish import publish_proof
from review.decisions import confirm_choice
from review.history import ReviewChoice, register_review_round
from review.notes import record_note
from samples.browser import Browser, choice_form, running_desk
from transcript.importer import CueInput, import_revision
from transcript.revisions import CueRef

TRACK = "dock-correction"
PAIR = PairKey(TRACK, "r1", "r2")
ORIGINAL = (("A", "X"), ("B", "Y"), ("C", "Z"), ("D", "W"))
EDGES = ORIGINAL + (("A", "Y"), ("B", "X"), ("B", "Z"), ("C", "W"), ("D", "Y"))
NOTE = "「泊」读 bó"


def expect(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}：预期 {expected!r}，实得 {actual!r}")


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


def main():
    parser = argparse.ArgumentParser(description="东桥字幕校样勘误样例")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify", help="核对勘误前的发行和补签")
    server = commands.add_parser("serve", help="开启装有勘误样例的工作台")
    server.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "verify":
        verify()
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
