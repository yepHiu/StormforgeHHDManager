import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittest
from unittest.mock import patch
from dataclasses import asdict
from contextlib import nullcontext
import tempfile

from test_eject_sleep_protocol import FakeBackend
from src.core.eject_protocol import run
from src.core import safe_shutdown as safe


class SafeShutdownTests(unittest.TestCase):
    def test_success_closes_handles_without_pnp(self):
        backend = FakeBackend()
        result = asdict(run(backend, eject=False))
        self.assertTrue(safe.succeeded(result))
        self.assertFalse(backend.handles)
        self.assertNotIn('eject', backend.calls)
        self.assertTrue(backend.offline_state)

    def test_every_gate_failure_prevents_sleep(self):
        for failure in ('validate', 'open_disk', 'lock:E', 'lock:folder-mounted-volume',
                        'flush:E', 'dismount:E', 'offline', 'verify_offline', 'flush_disk'):
            with self.subTest(failure=failure):
                backend = FakeBackend(failure)
                result = asdict(run(backend, eject=False))
                self.assertFalse(safe.succeeded(result))
                self.assertNotIn('sleep', backend.calls)

    def test_uncertain_sleep_never_retries_or_remounts(self):
        backend = FakeBackend('sleep')
        result = asdict(run(backend, eject=False))
        self.assertFalse(safe.succeeded(result))
        self.assertEqual(backend.calls.count('sleep'), 1)
        self.assertNotIn('online', backend.calls)

    def test_close_failure_blocks_shutdown(self):
        backend = FakeBackend('close:disk')
        self.assertFalse(safe.succeeded(asdict(run(backend, eject=False))))

    def test_no_target_or_prior_attempt_never_inventories(self):
        for state in ({}, {'target': {'index': 3}, 'phase': 'sleep_dispatch'},
                      {'target': {'index': 3}, 'phase': 'sleep_accepted'}):
            with patch.object(safe, 'exclusive', return_value=nullcontext()), \
                 patch.object(safe, 'load_state', return_value=state), \
                 patch.object(safe, 'inventory') as inventory:
                self.assertFalse(safe.park()['ok'])
                inventory.assert_not_called()

    def test_journal_failure_prevents_sleep(self):
        backend = FakeBackend()
        def record(event, data):
            if event == 'sleep_dispatch':
                raise OSError('disk full')
        backend.record = record
        result = run(backend, eject=False)
        self.assertFalse(result.sleep_accepted)
        self.assertNotIn('sleep', backend.calls)

    def test_failed_result_never_calls_shutdown(self):
        with patch('subprocess.run') as command:
            with self.assertRaises(RuntimeError):
                safe.request_shutdown({'ok': False})
            command.assert_not_called()

    def test_shutdown_has_no_force_flag(self):
        with patch('subprocess.run') as command:
            command.return_value.returncode = 0
            safe.request_shutdown({'ok': True})
            self.assertEqual(command.call_args.args[0], ['shutdown.exe', '/s', '/t', '0'])

    def test_journal_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(safe, 'state_path', return_value=Path(directory) / 'state.json'):
            safe.save_state({'phase': 'sleep_dispatch'})
            self.assertEqual(safe.load_state()['phase'], 'sleep_dispatch')

    def test_park_persists_outcome_and_blocks_repeat(self):
        # Current park() reads GUI shutdown_disks.json and sets overall phase to
        # 'blocked' when SLEEP was attempted but did not succeed (slot phase may
        # still be 'isolated'). Fixtures follow that contract; parking behavior
        # is not changed to match the older test.
        for failure, phase in ((None, 'sleep_accepted'), ('sleep', 'blocked'), ('lock:E', 'armed')):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory, \
                 patch.object(safe, 'state_path', return_value=Path(directory) / 'state.json'), \
                 patch.object(safe, 'get_base_path', return_value=directory), \
                 patch.object(safe, 'current_boot_id', return_value='boot-test'), \
                 patch.object(safe, 'exclusive', side_effect=lambda: nullcontext()), \
                 patch.object(safe, 'inventory') as inventory, \
                 patch.object(safe, 'WindowsBackend') as factory:
                managed_id = 'USB-TARGET|ABC'
                manifest = {
                    'managed_disk_whitelist': [managed_id],
                    'disks': [{
                        'index': 3, 'serial_number': 'ABC', 'pnp_id': 'USB-TARGET',
                        'model': 'Test Disk', 'managed_id': managed_id,
                        'is_removable': True,
                    }],
                }
                (Path(directory) / 'shutdown_disks.json').write_text(
                    __import__('json').dumps(manifest), encoding='utf-8')
                inventory.return_value = {
                    'disk': {'SerialNumber': 'ABC', 'BusType': 'USB', 'IsBoot': False,
                             'IsSystem': False, 'IsOffline': False, 'Size': 100,
                             'Number': 3, 'PartitionStyle': 'GPT'},
                    'volumes': [{'DriveLetter': None}],
                    'physical': [], 'managers': [], 'pagefiles': [],
                }
                safe.save_state({'phase': 'armed', 'boot_id': 'boot-test'})
                backend = FakeBackend(failure)
                def create(snapshot, serial, record, **kwargs):
                    backend.record = record
                    return backend
                factory.side_effect = create
                result = safe.park()
                self.assertEqual(result['ok'], failure is None, result)
                self.assertEqual(safe.load_state()['phase'], phase)
                self.assertNotIn('eject', backend.calls)
                if phase != 'armed':
                    self.assertFalse(safe.park()['ok'])
                    self.assertEqual(inventory.call_count, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
