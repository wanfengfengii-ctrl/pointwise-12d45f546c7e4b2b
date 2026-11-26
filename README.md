# 东桥口述史字幕校样台

东桥社区口述史展的志愿者手工整理采访字幕。编辑交付剪辑稿和人工对照依据，语言校对员在浏览器里确认容易读错的具体台词。排演员用发行号领取固定字幕和打印校样。

## 运行

使用 Python 3.11 标准库。

```sh
python3 -B check_project.py
python3 -B demo.py
```

演示在独立临时 SQLite 库中导入底稿、添加备注、对照两版、从两个 HTTP 客户端提交实际表单、推进新稿、发行并重开领取。示例输入和手算预期分别在 `samples/exhibition.json` 和 `samples/expected.json`。

勘误核验与网页演示见《勘误样例》（`CORRECTION.md`），统一入口：

```sh
python3 -B verify_correction.py
python3 -B -m samples.correction_case demo
```

`verify_correction.py` 先跑 `check_project.py` 的业务回归，再跑 `samples.correction_case verify` 的勘误核验；任一断言失败即以非零退出。`demo` 演示一次网页勘误（勾选待撤候选、填写原因、选必保、预览、调整后重预览、批准）以及新旧发行号的实际领取。

用 `python3 -B -m desk.http exhibition.sqlite3 --port 8000` 启动本地工作台。启动会创建缺失的表，并继续使用库中已有的轮、稿件、备注、确认和发行。

## 准备自己的校对轮

应用通过以下 Python 接口准备整稿和人工对照。写接口管理自己的 SQLite 事务，应在没有外层事务的连接上调用。`connect_database` 会启用外键并在退出时关闭连接。

```python
from comparison.evidence import EditorialEvidence
from comparison.intake import register_pair
from comparison.pairs import CandidateEdge, PairKey
from desk.http import connect_database, initialize_database
from review.history import register_review_round
from review.notes import record_note
from transcript.importer import CueInput, import_revision
from transcript.revisions import CueRef

path = "exhibition.sqlite3"
initialize_database(path)
with connect_database(path) as db:
    register_review_round(db, "exhibition", "dock")
    import_revision(db, "dock", "draft", [CueInput("A", 500, 1400, "船靠岸了。")])
    source = CueRef("dock", "draft", "A")
    record_note(db, source, "「岸」读 àn")
    import_revision(db, "dock", "edit", [CueInput("X", 300, 1200, "船靠岸了。")])
    target = CueRef("dock", "edit", "X")
    register_pair(db, PairKey("dock", "draft", "edit"), [
        EditorialEvidence(CandidateEdge(source, target), "同一次靠岸叙述")
    ])
```

| 业务接口 | 调用方式 | 结果 |
| --- | --- | --- |
| 导入稿件 | `transcript.importer.import_revision(db, track, revision, cues)` | 返回冻结稿。坏区间、重复出现号或版号抛出 `ImportRejected`，整稿回滚 |
| 登记对照 | `comparison.intake.register_pair(db, key, evidence)` | 返回该版对累计的候选。非邻接、串轨串版、未知出现或已有边依据冲突抛出 `PairRejected`，整批回滚 |
| 录入备注 | `review.notes.record_note(db, source, text)` | 返回含原稿和原出现的备注。未知出现抛出 `UnknownNoteCue` |
| 打开对照 | `GET /desk?round=exhibition&old=draft&new=edit` | 打开可提交的 HTML。缺失对照返回 404 和不可复核页 |
| 正式确认 | `POST /confirm` 或 `review.decisions.confirm_choice(db, choice)` | 使用表单中的轮、版对和两端出现。共同可行返回 200，冲突返回 409 和可继续复核的原版对，无效引用返回 404 |
| 发行校样 | `POST /publish` 或 `release.publish.publish_proof(db, round_id, revision)` | 从 `GET /round?round=exhibition` 打开发行表单。成功返回 201、新发行号及领取入口，待复核返回 409，指定稿已经更新或不可用返回 404 |
| 按号领取 | `GET /proofs/1/subtitles`、`GET /proofs/1/print` 或 `release.playback.read_proof(db, number)` | 返回原发行快照。未知号返回 404 或抛出 `ProofNotFound` |
| 版对勘误 | `GET /correction?round=exhibition&old=draft&new=edit`、`POST /correction/preview`、`POST /correction/approve` 或 `correction.service.preview_correction / approve_correction` | 在同一相邻版对上勾选待撤候选、填原因、选各轮必保确认后预览逐轮拟撤确认。预览不落账；批准按现况复核，整组可行才撤销所指确认实例并标记候选，否则退回新预览且原账不动 |

稿件身份使用 `CueRef(track, revision, cue_id)`。字幕和打印使用录入顺序，时间用整数毫秒表示，起止相等时保留。版次相邻关系按同轨成功导入的顺序确定。对照支持补录新候选，同一条边以相同依据重投时合并，已记录的依据保留原内容。

每条原字幕必须对应一条候选，同一版对的替代出现最多使用一次。正式确认必须在同一套逐版对应中同时成立。旧页继续提交原见版对，页面按最新正式记录返回可继续的选择。发行前还要检查每条适用备注在全部可行对应中的当前落点。缺少对照、无完整对应或批注仍可落到多处时，继续使用已有发行，并从工作台处理待复核稿。编号领取始终读取固定快照，包含稿件原序、原毫秒、文字及每条备注的原稿和原出现。

一笔勘误只处理同轨的一个相邻版对，该轨所有已登记校对轮分别核定，其他版对的正式确认照常有效。预览给出每轮一组满足必保项的包含极小撤销方案（逐项加回任一拟撤确认都会让该轮无解），撤去候选后连不带确认的完整对应也做不到、或必保项无法同时满足时，页面说明冲突并保留输入。已撤候选只是被标记为不再有效，原候选边和编辑依据仍保留，重投同一依据不会恢复；它不再参与旧表单确认或发行资格，随后按正常规则重新确认时算新实例。已撤销确认的批准只绑定预览所见的确认实例，期间的兼容补签允许保留，但同边重签产生的新实例不能凭旧批准撤销。原发行号始终交付原字幕和原打印校样，勘误后的新发行沿用备注落点审核。
