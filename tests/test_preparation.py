from comparison.evidence import EditorialEvidence, load_pair_evidence
from comparison.intake import PairRejected, register_pair
from comparison.pairs import CandidateEdge, PairKey, load_pair_set
from review.history import register_review_round
from review.notes import UnknownNoteCue, list_revision_notes, record_note
from samples.browser import Browser, choice_form, extract_forms, running_desk
from tests.support import ROUND, TRACK, ProjectTestCase, add_cues, seed_triangle
from transcript.catalog import are_adjacent, get_cue, get_revision, get_revision_chain
from transcript.importer import CueInput, ImportRejected, import_revision
from transcript.revisions import CueRef


class PreparationTests(ProjectTestCase):
    def test_open_clean_pair(self):
        with self.db() as db:
            seed_triangle(db)
        with running_desk(self.database_path) as origin:
            response = Browser(origin).open_pair(ROUND, 'r1', 'r2')
        self.assertEqual(response.status, 200)
        body = response.body
        self.assertEqual(body.count('我们到了。'), 2)
        self.assertLess(body.index('<article data-source="A">'), body.index('<article data-source="B">'))
        self.assertLess(body.index('<article data-source="B">'), body.index('<article data-source="C">'))
        targets = body.split('<ol id="target-revision">', 1)[1]
        self.assertLess(targets.index('data-cue="X"'), targets.index('data-cue="Y"'))
        self.assertLess(targets.index('data-cue="Y"'), targets.index('data-cue="Z"'))
        form = choice_form(body, 'C')
        self.assertEqual(list(form.options), ['Y', 'Z'])
        self.assertIn('80–180 ms', body)
        self.assertIn('430–630 ms', body)

    def test_edge_evidence(self):
        with self.db() as db:
            seed_triangle(db)
        with running_desk(self.database_path) as origin:
            body = Browser(origin).open_pair(ROUND, 'r1', 'r2').body
        first = body.split('<article data-source="A">', 1)[1].split('</article>', 1)[0]
        x = first.split('<li data-target="X">', 1)[1].split('</li>', 1)[0]
        z = first.split('<li data-target="Z">', 1)[1].split('</li>', 1)[0]
        self.assertIn('第一段靠岸叙述', x)
        self.assertNotIn('可能来自答话末段', x)
        self.assertIn('可能来自答话末段', z)
        self.assertNotIn('第一段靠岸叙述', z)

    def test_note_source(self):
        with self.db() as db:
            seed_triangle(db)
            before = list_revision_notes(db, TRACK, 'r1')
            with self.assertRaises(UnknownNoteCue):
                record_note(db, CueRef(TRACK, 'r1', 'missing'), '不应写入')
            self.assertEqual(list_revision_notes(db, TRACK, 'r1'), before)
        with running_desk(self.database_path) as origin:
            body = Browser(origin).open_pair(ROUND, 'r1', 'r2').body
        a = body.split('<article data-source="A">', 1)[1].split('</article>', 1)[0]
        c = body.split('<article data-source="C">', 1)[1].split('</article>', 1)[0]
        self.assertIn('r1 / A', a)
        self.assertIn('桥名的「东」读 dōng', a)
        self.assertIn('r1 / C', c)
        self.assertIn('「回」读 huí', c)
        self.assertNotIn('dōng', c)

    def test_missing_pair(self):
        with self.db() as db:
            register_review_round(db, ROUND, TRACK)
            add_cues(db, 'r1', 'A')
            add_cues(db, 'r2', 'X')
        with running_desk(self.database_path) as origin:
            response = Browser(origin).open_pair(ROUND, 'r1', 'r2')
        self.assertEqual(response.status, 404)
        self.assertIn('不可复核', response.body)
        self.assertEqual(extract_forms(response.body), [])

    def test_reject_reversed_interval(self):
        with self.db() as db:
            original = add_cues(db, 'r1', 'A')
            with self.assertRaises(ImportRejected):
                import_revision(db, TRACK, 'r2', [CueInput('X', 80, 80, '合法前条'),
                                                  CueInput('Y', 120, 119, '倒置')])
            self.assertEqual(get_revision(db, TRACK, 'r1'), original)
            self.assertIsNone(get_revision(db, TRACK, 'r2'))
            self.assertIsNone(get_cue(db, CueRef(TRACK, 'r2', 'X')))
            self.assertEqual(get_revision_chain(db, TRACK), (original,))
            fixed = import_revision(db, TRACK, 'r2', [CueInput('X', 80, 80, '合法前条'),
                                                       CueInput('Y', 119, 120, '修正')])
            self.assertTrue(are_adjacent(db, TRACK, 'r1', 'r2'))
            self.assertEqual(fixed.cues[0].interval.start_ms, fixed.cues[0].interval.end_ms)
            with self.assertRaises(ImportRejected):
                import_revision(db, TRACK, 'r2', [CueInput('Q', 0, 1, '重号')])
            with self.assertRaises(ImportRejected):
                import_revision(db, TRACK, 'r3', [CueInput('Q', False, 1, '非整数时间')])
            self.assertEqual(get_revision_chain(db, TRACK), (original, fixed))

    def test_reject_foreign_cue(self):
        key = PairKey(TRACK, 'r1', 'r2')
        with self.db() as db:
            seed_triangle(db)
            import_revision(db, 'other', 'r1', [CueInput('A', 900, 1120, '我们到了。')])
            local = get_cue(db, CueRef(TRACK, 'r1', 'A'))
            foreign = get_cue(db, CueRef('other', 'r1', 'A'))
            self.assertEqual((foreign.ref.cue_id, foreign.text), (local.ref.cue_id, local.text))
            original = load_pair_set(db, key)
            evidence = load_pair_evidence(db, key)
            bad = CandidateEdge(foreign.ref, CueRef(TRACK, 'r2', 'X'))
            with self.assertRaises(PairRejected):
                register_pair(db, key, [EditorialEvidence(key.edge('A', 'Y'), '合法补录'),
                                        EditorialEvidence(bad, '串轨')])
            self.assertEqual(load_pair_set(db, key), original)
            self.assertEqual(load_pair_evidence(db, key), evidence)
            wrong_side = CandidateEdge(CueRef(TRACK, 'r2', 'X'), CueRef(TRACK, 'r2', 'Y'))
            with self.assertRaises(PairRejected):
                register_pair(db, key, [EditorialEvidence(wrong_side, '串版')])
            self.assertEqual(load_pair_set(db, key), original)

    def test_reject_nonadjacent(self):
        with self.db() as db:
            seed_triangle(db)
            add_cues(db, 'r3', 'U')
            key = PairKey(TRACK, 'r1', 'r3')
            with self.assertRaises(PairRejected):
                register_pair(db, key, [EditorialEvidence(key.edge('A', 'U'), '跨过中间稿')])
            self.assertIsNone(load_pair_set(db, key))
            self.assertTrue(are_adjacent(db, TRACK, 'r2', 'r3'))

    def test_pair_supplement_preserves_prior_evidence(self):
        with self.db() as db:
            seed_triangle(db)
            key = PairKey(TRACK, 'r1', 'r2')
            addition = EditorialEvidence(key.edge('A', 'Y'), '新找到的剪辑记录')
            supplemented = register_pair(db, key, [addition])
            self.assertEqual(register_pair(db, key, [addition]), supplemented)
            with self.assertRaises(PairRejected):
                register_pair(db, key, [EditorialEvidence(key.edge('B', 'Z'), '本批新材料'),
                                        EditorialEvidence(key.edge('A', 'X'), '冲突依据')])
            self.assertEqual(load_pair_set(db, key), supplemented)
            evidence = load_pair_evidence(db, key)
            self.assertEqual(evidence[key.edge('A', 'X')], '第一段靠岸叙述')
            self.assertEqual(evidence[addition.edge], addition.text)
            self.assertNotIn(key.edge('B', 'Z'), evidence)
