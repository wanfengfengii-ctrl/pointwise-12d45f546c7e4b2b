import re

from comparison.evidence import EditorialEvidence, load_pair_evidence
from comparison.intake import register_pair
from comparison.pairs import load_pair_set
from correction.forms import ChoiceFormError, parse_approval_form, parse_correction_form
from correction.planning import is_minimal
from correction.service import (
    CorrectionApproval,
    CorrectionRequest,
    approve_correction,
    preview_correction,
)
from correction.storage import list_correction_records, list_withdrawn_edges
from release.publish import publish_proof
from review.decisions import confirm_choice
from review.history import (
    ReviewChoice,
    list_confirmation_instances,
    list_confirmations,
)
from samples.correction_case import (
    EDGES,
    PAIR,
    REASON,
    TRACK,
    edge_token,
    prepare,
)
from samples.browser import (
    Browser,
    approval_form,
    correction_form,
    running_desk,
)
from tests.support import ProjectTestCase
from transcript.catalog import get_revision


def names(instances):
    return sorted((item.choice.edge.source.cue_id, item.choice.edge.target.cue_id)
                  for item in instances)


class CorrectionPlanningTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        prepare(self.database_path)

    def _sources(self, db):
        return tuple(cue.ref for cue in get_revision(db, TRACK, PAIR.old).in_original_order())

    def test_minimal_plans_and_conflict(self):
        with self.db() as db:
            sources = self._sources(db)
            keep_cz_dw = frozenset({PAIR.edge('C', 'Z'), PAIR.edge('D', 'W')})
            preview = preview_correction(
                db, CorrectionRequest(PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}), keep_cz_dw)).preview
            self.assertTrue(preview.feasible)
            plans = {plan.round_id: plan for plan in preview.plans}
            self.assertEqual(names(plans['R1'].revoke_instances), [('A', 'X'), ('B', 'Y')])
            self.assertEqual(names(plans['R1'].keep_instances), [('C', 'Z'), ('D', 'W')])
            self.assertEqual(names(plans['R2'].revoke_instances), [('A', 'X')])
            for plan in preview.plans:
                self.assertTrue(is_minimal(sources, preview.material_edges, plan))
            # AX 必保：R1 撤 BY、CZ、DW。
            preview_b = preview_correction(
                db, CorrectionRequest(PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                                      frozenset({PAIR.edge('A', 'X')}))).preview
            r1_b = next(plan for plan in preview_b.plans if plan.round_id == 'R1')
            self.assertEqual(names(r1_b.revoke_instances),
                             [('B', 'Y'), ('C', 'Z'), ('D', 'W')])
            self.assertTrue(is_minimal(sources, preview_b.material_edges, r1_b))
            # 同时必保 AX、CZ 且撤 BY：冲突。
            conflict = preview_correction(
                db, CorrectionRequest(PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                                      frozenset({PAIR.edge('A', 'X'), PAIR.edge('C', 'Z')}))).preview
            self.assertFalse(conflict.feasible)
            self.assertTrue(conflict.conflicts)
            # 预览不改账。
            self.assertEqual(len(list_confirmations(db, 'R1')), 4)

    def test_preview_does_not_mutate(self):
        with self.db() as db:
            before = (load_pair_set(db, PAIR, include_withdrawn=True),
                      list_confirmations(db, 'R1'), list_confirmations(db, 'R2'))
            preview_correction(
                db, CorrectionRequest(PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}), frozenset()))
            after = (load_pair_set(db, PAIR, include_withdrawn=True),
                     list_confirmations(db, 'R1'), list_confirmations(db, 'R2'))
            self.assertEqual(before, after)
            self.assertEqual(list_withdrawn_edges(db, PAIR), ())


class CorrectionApprovalTests(ProjectTestCase):
    def _approve(self, db, request, preview):
        return approve_correction(db, CorrectionApproval(
            request,
            {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
             for plan in preview.plans},
            {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
             for plan in preview.plans},
        ))

    def test_apply_filters_candidate_and_blocks_old_form(self):
        prepare(self.database_path)
        with self.db() as db:
            request = CorrectionRequest(
                PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                frozenset({PAIR.edge('C', 'Z'), PAIR.edge('D', 'W')}))
            preview = preview_correction(db, request).preview
            outcome = self._approve(db, request, preview)
            self.assertEqual(outcome.status, 'applied')
            self.assertNotIn(PAIR.edge('B', 'Y'), load_pair_set(db, PAIR).edges)
            self.assertIn(PAIR.edge('B', 'Y'),
                          load_pair_set(db, PAIR, include_withdrawn=True).edges)
            # 原依据保留，重投同一依据不恢复候选。
            self.assertIn(PAIR.edge('B', 'Y'), load_pair_evidence(db, PAIR))
            register_pair(db, PAIR, [EditorialEvidence(PAIR.edge('B', 'Y'), '编辑对照 B→Y')])
            self.assertNotIn(PAIR.edge('B', 'Y'), load_pair_set(db, PAIR).edges)
            # 旧表单不能再确认 BY。
            self.assertEqual(
                confirm_choice(db, ReviewChoice('R1', PAIR, PAIR.edge('B', 'Y'))).status,
                'unavailable')
            # 两轮仍完整，可发行；记录含原因。
            for round_id in ('R1', 'R2'):
                self.assertEqual(publish_proof(db, round_id, PAIR.new).status, 'published')
            records = list_correction_records(db, PAIR)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].reason, REASON)
            withdrawn = list_withdrawn_edges(db, PAIR)
            self.assertEqual([(w.edge.source.cue_id, w.edge.target.cue_id) for w in withdrawn],
                             [('B', 'Y')])
            self.assertEqual(withdrawn[0].reason, REASON)

    def test_stale_approval_rejected_then_fresh_apply(self):
        prepare(self.database_path)
        with self.db() as db:
            request = CorrectionRequest(
                PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                frozenset({PAIR.edge('C', 'Z')}))
            preview = preview_correction(db, request).preview
            approval = CorrectionApproval(
                request,
                {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
                 for plan in preview.plans},
                {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
                 for plan in preview.plans},
            )
            # 第二窗口补签 BY，改变 R2 现况。
            self.assertEqual(
                confirm_choice(db, ReviewChoice('R2', PAIR, PAIR.edge('B', 'Y'))).status,
                'confirmed')
            stale = approve_correction(db, approval)
            self.assertEqual(stale.status, 'stale')
            # 原账不动。
            self.assertIn(PAIR.edge('B', 'Y'),
                          {item.choice.edge for item in list_confirmation_instances(db, 'R2')})
            self.assertEqual(list_withdrawn_edges(db, PAIR), ())
            fresh = preview_correction(db, request).preview
            self.assertTrue(fresh.feasible)
            applied = self._approve(db, request, fresh)
            self.assertEqual(applied.status, 'applied')

    def test_compatible_late_sign_keeps_approval(self):
        prepare(self.database_path, compatible_late=True)
        with self.db() as db:
            request = CorrectionRequest(
                PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                frozenset({PAIR.edge('C', 'Z')}))
            preview = preview_correction(db, request).preview
            approval = CorrectionApproval(
                request,
                {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
                 for plan in preview.plans},
                {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
                 for plan in preview.plans},
            )
            self.assertEqual(
                confirm_choice(db, ReviewChoice('R2', PAIR, PAIR.edge('D', 'W'))).status,
                'confirmed')
            outcome = approve_correction(db, approval)
            self.assertEqual(outcome.status, 'applied')
            self.assertIn(PAIR.edge('D', 'W'),
                          {item.choice.edge for item in list_confirmation_instances(db, 'R2')})

    def test_reinitialize_preserves_corrections(self):
        from desk.http import initialize_database
        prepare(self.database_path)
        with self.db() as db:
            request = CorrectionRequest(
                PAIR, REASON, frozenset({PAIR.edge('B', 'Y')}),
                frozenset({PAIR.edge('C', 'Z'), PAIR.edge('D', 'W')}))
            preview = preview_correction(db, request).preview
            self._approve(db, request, preview)
            before = (load_pair_set(db, PAIR), list_withdrawn_edges(db, PAIR),
                      list_correction_records(db, PAIR))
        initialize_database(self.database_path)
        with self.db() as db:
            after = (load_pair_set(db, PAIR), list_withdrawn_edges(db, PAIR),
                     list_correction_records(db, PAIR))
            self.assertEqual(before, after)


class CorrectionFormTests(ProjectTestCase):
    def test_form_roundtrip_and_validation(self):
        encoded = (
            f'track={TRACK}&old=r1&new=r2&reason=误录原因'
            f'&withdraw={edge_token("B", "Y")}'
            f'&keep={edge_token("C", "Z")}&keep={edge_token("D", "W")}'
        )
        request = parse_correction_form(encoded)
        self.assertEqual(request.withdrawn, frozenset({PAIR.edge('B', 'Y')}))
        self.assertEqual(request.kept_edges,
                         frozenset({PAIR.edge('C', 'Z'), PAIR.edge('D', 'W')}))
        with self.assertRaises(ChoiceFormError):
            parse_correction_form(f'track={TRACK}&old=r1&new=r2&reason='
                                  f'&withdraw={edge_token("B", "Y")}')
        with self.assertRaises(ChoiceFormError):
            parse_correction_form(
                f'track={TRACK}&old=r1&new=r2&reason=x'
                f'&withdraw={edge_token("B", "Y")}&keep={edge_token("B", "Y")}')
        with self.assertRaises(ChoiceFormError):
            parse_correction_form(f'track={TRACK}&old=r1&new=r2&reason=x')

    def test_approval_requires_flag_and_complete_rounds(self):
        from correction.forms import parse_approval_form
        sep = chr(0x1f)
        base = (f'track={TRACK}&old=r1&new=r2&reason=误录'
                f'&withdraw={edge_token("B", "Y")}&approved=1')
        # 缺少 round 覆盖标记。
        with self.assertRaises(ChoiceFormError):
            parse_approval_form(
                base + f'&revoke_instance=R1{sep}3&keep_instance=R1{sep}4')
        # 序列字段引用了未覆盖的轮次。
        with self.assertRaises(ChoiceFormError):
            parse_approval_form(
                base + '&round=R1'
                + f'&revoke_instance=R2{sep}5&keep_instance=R1{sep}4')
        # 覆盖两轮、R2 撤销零项（无该轮序列字段）仍然合法。
        approval = parse_approval_form(
            base + '&round=R1&round=R2'
            + f'&revoke_instance=R1{sep}3&keep_instance=R1{sep}4')
        self.assertEqual(approval.revoked_sequences['R2'], ())
        self.assertEqual(approval.kept_sequences['R2'], ())


class CorrectionWebTests(ProjectTestCase):
    def test_web_preview_adjust_approve_and_proofs(self):
        issue = prepare(self.database_path)
        with running_desk(self.database_path) as origin:
            browser = Browser(origin)
            page = browser.visit('/correction?round=R1&old=r1&new=r2')
            self.assertEqual(page.status, 200)
            form = correction_form(page.body)
            self.assertEqual(len(form.checks['withdraw']), len(EDGES))
            first = dict(form.fields)
            first['reason'] = REASON
            first['withdraw'] = [edge_token('B', 'Y')]
            first_preview = browser.post_fields('/correction/preview', first)
            self.assertEqual(first_preview.status, 200)
            adjusted = dict(form.fields)
            adjusted['reason'] = REASON
            adjusted['withdraw'] = [edge_token('B', 'Y')]
            adjusted['keep'] = [edge_token('C', 'Z'), edge_token('D', 'W')]
            second = browser.post_fields('/correction/preview', adjusted)
            self.assertIn('data-status="preview"', second.body)
            applied = browser.post_fields(
                '/correction/approve', approval_form(second.body).fields)
            self.assertEqual(applied.status, 200)
            self.assertIn('data-status="applied"', applied.body)
            # 旧号原样、新号备注落到 X。
            old = browser.visit(f'/proofs/{issue}/subtitles').json()
            self.assertEqual([row['cue_id'] for row in old['rows']], ['X', 'Y', 'Z', 'W'])
            new_issue = browser.publish('R1')
            number = int(re.search(r'data-proof="([0-9]+)"', new_issue.body).group(1))
            fresh = browser.visit(f'/proofs/{number}/subtitles').json()
            note_rows = [(row['cue_id'], note['source'])
                         for row in fresh['rows'] for note in row['notes']]
            self.assertEqual(note_rows,
                             [('X', {'track': TRACK, 'revision': 'r1', 'cue_id': 'B'})])
            self.assertEqual(browser.visit(f'/proofs/{number}/print').status, 200)
            # 勘误页可查回已撤候选与原因，且 BY 不可再勾选。
            reopened = correction_form(
                browser.visit('/correction?round=R1&old=r1&new=r2').body)
            self.assertFalse(any(edge_token('B', 'Y') in value
                                 for value in reopened.checks.get('withdraw', [])))

    def test_web_conflict_keeps_input(self):
        prepare(self.database_path)
        with running_desk(self.database_path) as origin:
            browser = Browser(origin)
            form = correction_form(
                browser.visit('/correction?round=R1&old=r1&new=r2').body)
            fields = dict(form.fields)
            fields['reason'] = '冲突试探'
            fields['withdraw'] = [edge_token('B', 'Y')]
            fields['keep'] = [edge_token('A', 'X'), edge_token('C', 'Z')]
            response = browser.post_fields('/correction/preview', fields)
            self.assertEqual(response.status, 200)
            self.assertIn('data-conflict="1"', response.body)
            self.assertIn('冲突试探', response.body)
            self.assertNotIn('/correction/approve', response.body)
