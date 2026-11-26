from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from comparison.evidence import EditorialEvidence
from comparison.intake import register_pair
from comparison.pairs import PairKey
from demo import import_sample_revision, install_sample_pair, load_sample, start_sample
from desk.http import connect_database, initialize_database
from review.history import register_review_round
from transcript.importer import CueInput, import_revision


TRACK = 'dock'
ROUND = 'east-bridge'


def add_cues(db, revision, *ids, track=TRACK):
    entries = [CueInput(cue_id, index * 100, index * 100 + 40, f'{cue_id} 台词')
               for index, cue_id in enumerate(ids)]
    return import_revision(db, track, revision, entries)


def add_pair(db, old, new, *edges, track=TRACK):
    key = PairKey(track, old, new)
    return register_pair(db, key, [EditorialEvidence(key.edge(source, target), f'{source} 对 {target} 的编辑考据')
                                   for source, target in edges])


def seed_triangle(db):
    data = load_sample()
    start_sample(db, data)
    import_sample_revision(db, data, 'r2')
    install_sample_pair(db, data, 'r1', 'r2')


def seed_single(db):
    register_review_round(db, ROUND, TRACK)
    add_cues(db, 'r1', 'A')
    add_cues(db, 'r2', 'X')
    add_pair(db, 'r1', 'r2', ('A', 'X'))


class ProjectTestCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='east-bridge-tests-')
        self.addCleanup(directory.cleanup)
        self.database_path = Path(directory.name) / 'test.sqlite3'
        initialize_database(self.database_path)

    def db(self):
        return connect_database(self.database_path)
