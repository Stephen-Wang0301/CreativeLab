"""Offline burst on the real pilot queue. No account, credentials or network required."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import dependencies
dependencies()
from study import pilot_protocol, pilot_provider
from study.engine import Study
from study.storage import LiveTestStore


class QueueTests(unittest.TestCase):
    def test_concurrent_submissions_are_queued_and_one_rate_limit_is_retried(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        store = LiveTestStore(Path(temp) / 'offline')
        self.addCleanup(store.db.close)
        self.now = 1800000000
        study = Study(store, clock=lambda: self.now)
        jobs = study.jobs
        self.addCleanup(jobs.close)
        self.enterContext(patch.object(jobs, 'enabled', return_value=True))
        self.enterContext(patch.object(pilot_provider, 'endpoint', return_value=(pilot_provider.REFERENCE, 'sync')))
        self.enterContext(patch.object(pilot_provider, 'credential', return_value='offline'))
        self.enterContext(patch.object(pilot_provider, 'download', return_value=('png', b'isolated')))
        study.change_settings('pilot', dict(op='recruiting',value=False))
        study.change_settings('pilot', dict(op='revision',protocol=pilot_protocol.template1221()))
        invite = study.change_settings('pilot', dict(op='recruiting',value=True))['invite']
        gate = threading.Event()
        self.addCleanup(gate.set)
        mutex = threading.Lock()
        calls, successes = Counter(), Counter()
        current = peak = 0

        def fake(job):
            nonlocal current, peak
            key = job['id']
            with mutex:
                first = not calls
                calls[key] += 1
                current += 1
                peak = max(peak,current)
            try:
                if not gate.wait(15):
                    raise RuntimeError('worker timeout')
                if first:
                    raise pilot_provider.Rejected('http_429')
                with mutex:
                    successes[key] += 1
                return dict(url='offline')
            finally:
                with mutex:
                    current -= 1

        self.enterContext(patch.object(pilot_provider, 'call', side_effect=fake))

        def submit(token, view, content):
            return study.action('pilot', token, dict(op='submit', content=content, seq=view['seq'],
                                edit_version=view['edit_version'], command=secrets.token_hex(16)))

        population = 16
        barrier = threading.Barrier(population, timeout=25)
        def participant(i):
            _, _, token = study.join('pilot', dict(invite=invite, nonce=secrets.token_hex(16),
                                    consent=True, adult=True), test_group=['G0','G1','G2'][i%3])
            view = study.view('pilot',token)
            initial = submit(token, view, {q['id']:q['options'][0] for q in view['questions']})
            barrier.wait()
            submit(token, initial, dict(i1='光影',i2='咖啡',i3='香气',prompt='图片'+str(i)))
            return token

        def counts():
            with store.lock:
                return dict(store.db.execute('SELECT status,count(*) FROM creative_jobs GROUP BY status'))

        with ThreadPoolExecutor(max_workers=population) as pool:
            tokens = list(pool.map(participant, range(population)))
        self.assertEqual(counts(), {'queued':population})
        for _ in range(10):
            self.now += 4
            jobs.tick()
        deadline = time.monotonic()+5
        while current < 5 and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(counts(), {'queued':11,'sending':5})
        self.assertEqual(peak,5)
        gate.set()
        for _ in range(100):
            if counts() == {'done':population}:
                break
            self.now += 4
            jobs.tick()
            time.sleep(.025)
        self.assertEqual(counts(), {'done':population})
        self.assertEqual(peak,5)
        self.assertEqual(sum(calls.values()), population + 1)
        self.assertEqual(len(successes),population)
        self.assertEqual(max(successes.values()),1)
        for token in tokens:
            with store.lock:
                row = study.authenticate(store.db,'pilot',token)
                entry, = jobs.entries(store.db,row['id'])
            self.assertTrue((store.participant_path(row)/'images'/entry['file']).exists())


if __name__ == '__main__':
    unittest.main()
