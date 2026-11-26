from comparison.pairs import PairKey
from review.history import ReviewChoice, list_confirmations, register_review_round
from samples.browser import Browser, choice_form, proof_number, running_desk
from tests.support import ROUND, TRACK, ProjectTestCase, add_cues, add_pair, seed_single, seed_triangle


class ReviewTests(ProjectTestCase):
    def assert_records(self, expected, round_id=ROUND):
        with self.db() as db:
            self.assertEqual(list_confirmations(db, round_id), tuple(expected))

    def assert_issued_origins(self, browser, number, revision, expected):
        response = browser.visit(f'/proofs/{number}/subtitles')
        self.assertEqual(response.status, 200)
        proof = response.json()
        self.assertEqual(proof['revision'], revision)
        actual = [(row['cue_id'], note['source']['track'], note['source']['revision'], note['source']['cue_id'])
                  for row in proof['rows'] for note in row['notes']]
        self.assertEqual(actual, expected)

    def test_single_review(self):
        key = PairKey(TRACK, 'r1', 'r2')
        with self.db() as db:
            seed_single(db)
        with running_desk(self.database_path) as origin:
            browser = Browser(origin)
            page = browser.open_pair(ROUND, 'r1', 'r2')
            self.assertEqual(page.status, 200)
            form = choice_form(page.body, 'A')
            self.assertEqual(form.options, {'X': 'X'})
            response = browser.submit(form, 'X')
            self.assertEqual(response.status, 200)
            self.assertIn('data-status="confirmed"', response.body)
            self.assertIn('r1 / A → r2 / X', response.body)
            self.assertEqual(browser.submit(form, 'X').status, 200)
        self.assert_records([ReviewChoice(ROUND, key, key.edge('A', 'X'))])

    def test_duplicate_form_roundtrip(self):
        key = PairKey(TRACK, 'r1', 'r2')
        with self.db() as db:
            seed_triangle(db)
            register_review_round(db, 'second-round', TRACK)
        with running_desk(self.database_path) as origin:
            for round_id, selected in ((ROUND, 'Y'), ('second-round', 'Z')):
                with self.subTest(selected=selected):
                    browser = Browser(origin)
                    page = browser.open_pair(round_id, 'r1', 'r2')
                    form = choice_form(page.body, 'C')
                    self.assertNotEqual(form.options['Y'], form.options['Z'])
                    reply = browser.submit(form, selected)
                    self.assertEqual(reply.status, 200)
                    self.assertIn(f'r1 / C → r2 / {selected}', reply.body)
                    self.assert_records([ReviewChoice(round_id, key, key.edge('C', selected))], round_id)

    def test_conflicting_open_pages(self):
        key = PairKey(TRACK, 'r1', 'r2')
        a = ReviewChoice(ROUND, key, key.edge('A', 'X'))
        c = ReviewChoice(ROUND, key, key.edge('C', 'Z'))
        with self.db() as db:
            seed_triangle(db)
        with running_desk(self.database_path) as origin:
            first, second = Browser(origin), Browser(origin)
            a_form = choice_form(first.open_pair(ROUND, 'r1', 'r2').body, 'A')
            c_form = choice_form(second.open_pair(ROUND, 'r1', 'r2').body, 'C')
            self.assertEqual(set(c_form.options), {'Y', 'Z'})
            self.assertEqual(first.submit(a_form, 'X').status, 200)
            reply = second.submit(c_form, 'Y')
            self.assertEqual(reply.status, 409)
            self.assertIn('data-status="pending"', reply.body)
            self.assertIn('r1 → r2：A → X', reply.body)
            self.assert_records([a])
            retry = choice_form(reply.body, 'C')
            self.assertEqual(retry.fields['old'], 'r1')
            self.assertEqual(list(retry.options), ['Z'])
            self.assertEqual(second.submit(retry, 'Z').status, 200)
            self.assert_records([a, c])
            number = proof_number(second.publish(ROUND))
            self.assert_issued_origins(second, number, 'r2', [('X', TRACK, 'r1', 'A'),
                                                            ('Y', TRACK, 'r1', 'B'), ('Z', TRACK, 'r1', 'C')])

    def test_compatible_old_page(self):
        key = PairKey(TRACK, 'r1', 'r2')
        with self.db() as db:
            seed_triangle(db)
        with running_desk(self.database_path) as origin:
            first, second = Browser(origin), Browser(origin)
            a_form = choice_form(first.open_pair(ROUND, 'r1', 'r2').body, 'A')
            old_form = choice_form(second.open_pair(ROUND, 'r1', 'r2').body, 'C')
            self.assertEqual(first.submit(a_form, 'X').status, 200)
            with self.db() as db:
                add_cues(db, 'r3', 'U', 'V', 'W')
            before_material = second.submit(old_form, 'Z')
            self.assertEqual(before_material.status, 409)
            self.assertIn('还有相邻版对照未登记', before_material.body)
            self.assert_records([ReviewChoice(ROUND, key, key.edge('A', 'X'))])
            with self.db() as db:
                add_pair(db, 'r2', 'r3', ('X', 'U'), ('Y', 'V'), ('Z', 'W'))
            self.assertEqual(second.submit(old_form, 'Y').status, 409)
            self.assert_records([ReviewChoice(ROUND, key, key.edge('A', 'X'))])
            reply = second.submit(old_form, 'Z')
            self.assertEqual(reply.status, 200)
            self.assertIn('r1 / C → r2 / Z', reply.body)
            self.assertIn('当前稿 r3', reply.body)
            self.assert_records([ReviewChoice(ROUND, key, key.edge('A', 'X')),
                                 ReviewChoice(ROUND, key, key.edge('C', 'Z'))])
            number = proof_number(first.publish(ROUND))
            self.assert_issued_origins(first, number, 'r3', [('U', TRACK, 'r1', 'A'),
                                                           ('V', TRACK, 'r1', 'B'), ('W', TRACK, 'r1', 'C')])

    def test_old_pages_distinguish_histories_with_same_final_placements(self):
        with self.db() as db:
            seed_triangle(db)
        with running_desk(self.database_path) as origin:
            first, second = Browser(origin), Browser(origin)
            a = choice_form(first.open_pair(ROUND, 'r1', 'r2').body, 'A')
            c = choice_form(second.open_pair(ROUND, 'r1', 'r2').body, 'C')
            with self.db() as db:
                add_cues(db, 'r3', 'U', 'V', 'W')
                add_pair(db, 'r2', 'r3', ('X', 'U'), ('X', 'V'), ('Y', 'V'),
                         ('Y', 'W'), ('Z', 'W'), ('Z', 'U'))
            self.assertEqual(first.submit(a, 'X').status, 200)
            rejected = second.submit(c, 'Y')
            self.assertEqual(rejected.status, 409)
            self.assertEqual(set(choice_form(rejected.body, 'C').options), {'Z'})
            self.assertEqual(second.submit(c, 'Z').status, 200)
            self.assertEqual(first.publish(ROUND).status, 409)
            later = choice_form(first.open_pair(ROUND, 'r2', 'r3').body, 'X')
            self.assertEqual(first.submit(later, 'U').status, 200)
            number = proof_number(first.publish(ROUND))
            self.assert_issued_origins(first, number, 'r3', [('U', TRACK, 'r1', 'A'),
                                                           ('V', TRACK, 'r1', 'B'), ('W', TRACK, 'r1', 'C')])
