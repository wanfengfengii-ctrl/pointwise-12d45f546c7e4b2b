import re
import sqlite3

from comparison.evidence import load_pair_evidence
from comparison.pairs import PairKey, load_pair_set
from demo import import_sample_revision, install_sample_pair, load_sample, start_sample
from desk.http import initialize_database
from release.archive import load_proof
from release.playback import ProofNotFound, read_proof
from release.publish import publish_proof
from review.decisions import confirm_choice
from review.history import ReviewChoice, list_confirmations, load_review_round, register_review_round
from review.notes import list_revision_notes, record_note
from samples.browser import Browser, running_desk
from tests.support import ROUND, TRACK, ProjectTestCase, add_cues, add_pair, seed_single
from transcript.catalog import get_revision_chain
from transcript.revisions import CueRef


class ReleaseTests(ProjectTestCase):
    def test_ambiguous_proof_stays_pending(self):
        data = load_sample()
        with self.db() as db:
            start_sample(db, data)
            original = publish_proof(db, ROUND, 'r1')
            self.assertEqual(original.status, 'published')
            snapshot = read_proof(db, original.number)
            import_sample_revision(db, data, 'r2')
            install_sample_pair(db, data, 'r1', 'r2')
            pending = publish_proof(db, ROUND, 'r2')
            self.assertEqual((pending.status, pending.reason, pending.number), ('pending', 'ambiguous_notes', None))
            destinations = {item.note.source.cue_id: [cue.cue_id for cue in item.destinations]
                            for item in pending.placements}
            self.assertEqual(destinations, {'A': ['X', 'Z'], 'B': ['X', 'Y'], 'C': ['Y', 'Z']})
            self.assertIsNone(load_proof(db, original.number + 1))
            self.assertEqual(read_proof(db, original.number), snapshot)

    def test_no_full_matching(self):
        with self.db() as db:
            register_review_round(db, ROUND, TRACK)
            add_cues(db, 'r1', 'A', 'B')
            add_cues(db, 'r2', 'X', 'Y')
            self.assertEqual(publish_proof(db, ROUND, 'r2').reason, 'missing_pair')
            add_pair(db, 'r1', 'r2', ('A', 'X'), ('B', 'X'))
            outcome = publish_proof(db, ROUND, 'r2')
            self.assertEqual((outcome.status, outcome.reason), ('pending', 'no_full_matching'))
            self.assertIsNone(load_proof(db, 1))

    def test_empty_source_and_extra_target_occurrences(self):
        with self.db() as db:
            register_review_round(db, ROUND, TRACK)
            add_cues(db, 'r1')
            add_cues(db, 'r2', 'X', 'Y')
            add_pair(db, 'r1', 'r2')
            outcome = publish_proof(db, ROUND, 'r2')
            self.assertEqual(outcome.status, 'published')
            self.assertEqual([row.cue_id for row in read_proof(db, outcome.number).rows], ['X', 'Y'])
            add_cues(db, 'r3', 'U', 'V', 'W')
            add_pair(db, 'r2', 'r3', ('X', 'U'), ('Y', 'V'))
            outcome = publish_proof(db, ROUND, 'r3')
            self.assertEqual(outcome.status, 'published')
            self.assertEqual([row.cue_id for row in read_proof(db, outcome.number).rows], ['U', 'V', 'W'])

    def test_only_annotated_destinations_need_to_be_unique(self):
        with self.db() as db:
            register_review_round(db, ROUND, TRACK)
            add_cues(db, 'r1', 'A', 'B', 'C')
            add_cues(db, 'r2', 'X', 'Y', 'Z')
            add_pair(db, 'r1', 'r2', ('A', 'X'), ('B', 'Y'), ('B', 'Z'), ('C', 'Y'), ('C', 'Z'))
            record_note(db, CueRef(TRACK, 'r1', 'A'), '底稿读音')
            record_note(db, CueRef(TRACK, 'r2', 'X'), '剪辑稿断词')
            add_cues(db, 'r1', 'A', track='other')
            record_note(db, CueRef('other', 'r1', 'A'), '其他采访')
            outcome = publish_proof(db, ROUND, 'r2')
            self.assertEqual(outcome.status, 'published')
            proof = read_proof(db, outcome.number)
            self.assertEqual([(note.source.revision, note.source.cue_id, note.text) for note in proof.rows[0].notes],
                             [('r1', 'A', '底稿读音'), ('r2', 'X', '剪辑稿断词')])
            self.assertEqual([row.notes for row in proof.rows[1:]], [(), ()])

    def test_read_frozen_proof_after_restart(self):
        data = load_sample()
        with self.db() as db:
            start_sample(db, data)
            number = publish_proof(db, ROUND, 'r1').number
        with running_desk(self.database_path) as origin:
            browser = Browser(origin)
            subtitles = browser.visit(f'/proofs/{number}/subtitles')
            printed = browser.visit(f'/proofs/{number}/print')
        self.assertEqual((subtitles.status, printed.status), (200, 200))
        rows = subtitles.json()['rows']
        self.assertEqual([(row['cue_id'], row['start_ms'], row['end_ms']) for row in rows],
                         [('A', 900, 1120), ('B', 100, 100), ('C', 500, 690)])
        self.assertEqual([row['notes'][0]['source']['cue_id'] for row in rows], ['A', 'B', 'C'])
        self.assertEqual(re.findall(r'data-cue="([^"]+)"', printed.body), ['A', 'B', 'C'])
        self.assertIn('原出处 dock / r1 / B', printed.body)
        with self.db() as db:
            import_sample_revision(db, data, 'r2')
            install_sample_pair(db, data, 'r1', 'r2')
            record_note(db, CueRef(TRACK, 'r2', 'Z'), '新增剪辑稿读音')
            record_note(db, CueRef(TRACK, 'r1', 'B'), '后来补到旧稿的备注')
            self.assertEqual([item.revision for item in get_revision_chain(db, TRACK)], ['r1', 'r2'])
        with running_desk(self.database_path) as origin:
            browser = Browser(origin)
            self.assertEqual(browser.visit(f'/proofs/{number}/subtitles'), subtitles)
            self.assertEqual(browser.visit(f'/proofs/{number}/print'), printed)
            self.assertEqual(browser.visit('/proofs/999/print').status, 404)
            self.assertEqual(browser.visit('/proofs/999/subtitles').status, 404)
        with self.db() as db:
            with self.assertRaises(ProofNotFound):
                read_proof(db, 999)

    def test_reinitialize_preserves_data(self):
        key = PairKey(TRACK, 'r1', 'r2')
        choice = ReviewChoice(ROUND, key, key.edge('A', 'X'))
        with self.db() as db:
            seed_single(db)
            note = record_note(db, CueRef(TRACK, 'r1', 'A'), '原备注')
            self.assertEqual(confirm_choice(db, choice).status, 'confirmed')
            number = publish_proof(db, ROUND, 'r2').number
            before = (load_review_round(db, ROUND), get_revision_chain(db, TRACK), load_pair_set(db, key),
                      load_pair_evidence(db, key), read_proof(db, number))
        initialize_database(self.database_path)
        initialize_database(self.database_path)
        with self.db() as db:
            after = (load_review_round(db, ROUND), get_revision_chain(db, TRACK), load_pair_set(db, key),
                     load_pair_evidence(db, key), read_proof(db, number))
            self.assertEqual(after, before)
            self.assertEqual(list_revision_notes(db, TRACK, 'r1'), (note,))
            self.assertEqual(list_confirmations(db, ROUND), (choice,))
            self.assertEqual(db.execute('SELECT number FROM proofs ORDER BY number').fetchall(), [(number,)])

    def test_archive_write_failure_rolls_back_issue(self):
        with self.db() as db:
            seed_single(db)
            first = publish_proof(db, ROUND, 'r2')
            self.assertEqual(first.status, 'published')
            original = read_proof(db, first.number)
            db.execute('''
                CREATE TRIGGER refuse_issue AFTER INSERT ON proofs
                BEGIN SELECT RAISE(ABORT, '校样档案拒绝写入'); END
            ''')
            with self.assertRaises(sqlite3.IntegrityError):
                publish_proof(db, ROUND, 'r2')
            self.assertIsNone(load_proof(db, first.number + 1))
            self.assertEqual(read_proof(db, first.number), original)
            db.execute('DROP TRIGGER refuse_issue')
            self.assertEqual(publish_proof(db, ROUND, 'r2').number, first.number + 1)
