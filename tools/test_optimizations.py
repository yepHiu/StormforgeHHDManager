"""Portable regression tests for the v1.3.99+ safety/performance work.

All tests run on Linux with Windows/ATA/WMI stubs. They never open a real
disk or send ATA/SCSI commands.
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_stubs
linux_stubs.install()

from src.core import eject_records
from src.core.config_manager import (
    ConfigManager, default_config, sanitize_loaded_config,
)
from src.core.disk_action_gate import DiskActionGate, DiskBusy
from src.core.disk_identity import (
    STORAGE_BUS_TYPE_USB, is_managed_from_cache, normalize_serial,
    parse_storage_device_descriptor, validate_target_handle,
)
from src.core.history_manager import HistoryManager
from src.core.io_counters import (
    get_disk_io_snapshot, io_activity_changed, reset_snapshot_provider,
    set_snapshot_provider,
)
from src.core.native_eject import is_query_deferred, native_devicechange_reply
from src.core.user_notices import (
    SMART_DEFAULT_SECONDS, SMART_MIN_SECONDS, TRAY_SAFE_REMOVE_HINT,
    clamp_sleep_timer_minutes, clamp_smart_interval_seconds,
    shutdown_service_warning, smart_interval_warning,
)
from src.core.device_manager import DeviceManager, DiskInfo
from src.core.monitor_service import MonitorService
from src.hal import asm_commander
from src.hal.asm_commander import ASMCommander, SMART_COMMAND_TIMEOUT
from src.hal.removal_notifications import BCAST_QUERY_DENY, SafeRemovalPatcher
from src.utils.atomic_json import atomic_write_json


def _disk(index=4, serial="BRIDGE-E", pnp="USB\\VID_174C\\PNP-E", model="ASMT", removable=True):
    return DiskInfo(f"\\\\.\\PHYSICALDRIVE{index}", model, serial, index, "USB", removable, pnp)


def _reset_config(tmpdir, data=None):
    ConfigManager._instance = None
    os.environ["LOCALAPPDATA"] = str(tmpdir)
    mgr = ConfigManager("app_config.json")
    if data is not None:
        mgr.config.update(data)
        mgr.save_config()
        ConfigManager._instance = None
        mgr = ConfigManager("app_config.json")
    return mgr


class AtomicJsonAndConfigTests(unittest.TestCase):
    def tearDown(self):
        ConfigManager._instance = None
        os.environ.pop("LOCALAPPDATA", None)

    def test_atomic_write_leaves_original_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cfg.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('{"managed_disk_whitelist": ["KEEP-ME"]}')
            class Boom(dict):
                def __init__(self):
                    pass
            # json.dump on a broken object: use a default that raises mid-write
            # via a custom encoder path — simplest: patch dump.
            def exploding_dump(*a, **k):
                raise OSError("disk full")
            with patch("src.utils.atomic_json.json.dump", exploding_dump):
                with self.assertRaises(OSError):
                    atomic_write_json(path, {"managed_disk_whitelist": []})
            with open(path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["managed_disk_whitelist"], ["KEEP-ME"])

    def test_corrupt_config_does_not_wipe_file_or_invent_whitelist(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "StormForgeDiskManager"
            cfg_dir.mkdir()
            path = cfg_dir / "app_config.json"
            path.write_text("{not-json", encoding="utf-8")
            os.environ["LOCALAPPDATA"] = tmp
            ConfigManager._instance = None
            mgr = ConfigManager("app_config.json")
            self.assertEqual(mgr.get_managed_disk_whitelist(), set())
            self.assertEqual(path.read_text(encoding="utf-8"), "{not-json")

    def test_sanitize_clamps_intervals_and_sleep_timers(self):
        cleaned = sanitize_loaded_config({
            "intervals": {"A": 10, "B": "3600", "C": "nope"},
            "sleep_timers": {"A": -3, "B": 99, "C": "15"},
            "managed_disk_whitelist": ["  USB|SN  ", "", None, "USB|SN"],
            "device_inventory_interval_seconds": "15",
        })
        self.assertEqual(cleaned["intervals"]["A"], SMART_MIN_SECONDS)
        self.assertEqual(cleaned["intervals"]["B"], 3600)
        self.assertEqual(cleaned["intervals"]["C"], SMART_DEFAULT_SECONDS)
        self.assertEqual(cleaned["sleep_timers"]["A"], 0)
        self.assertEqual(cleaned["sleep_timers"]["B"], 60)
        self.assertEqual(cleaned["sleep_timers"]["C"], 15)
        self.assertEqual(cleaned["managed_disk_whitelist"], ["USB|SN"])
        self.assertEqual(cleaned["device_inventory_interval_seconds"], 15)

    def test_getters_clamp_and_default_sleep_is_never(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = _reset_config(tmp)
            self.assertEqual(mgr.get_sleep_timer("X"), 0)
            self.assertEqual(mgr.get_disk_interval("X"), 86400)
            mgr.set_disk_interval("X", 12)
            self.assertEqual(mgr.get_disk_interval("X"), SMART_MIN_SECONDS)
            mgr.set_sleep_timer("X", 1000)
            self.assertEqual(mgr.get_sleep_timer("X"), 60)

    def test_history_atomic_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = HistoryManager(filename="smart_history.json")
            # redirect file into tmp
            hist.filename = os.path.join(tmp, "smart_history.json")
            hist.history = {"SN": {"last_check": 1, "attributes": {}}}
            hist.save_history()
            self.assertTrue(os.path.exists(hist.filename))
            with open(hist.filename, "r", encoding="utf-8") as fh:
                self.assertIn("SN", json.load(fh))

    def test_requests_is_listed_in_requirements(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertIn("requests", req)


class IdentityTests(unittest.TestCase):
    def test_parse_descriptor_and_mismatch_refuses(self):
        raw = bytearray(64)
        serial = b"ABC123\0"
        raw[24:28] = (36).to_bytes(4, "little")
        raw[28] = STORAGE_BUS_TYPE_USB
        raw[36:36 + len(serial)] = serial
        parsed = parse_storage_device_descriptor(bytes(raw))
        self.assertEqual(parsed["serial"], "ABC123")

        disk = {"index": 4, "serial_number": "ABC123", "pnp_id": "USB\\X"}
        ident = {"index": 4, "serial": "ABC123", "bus_type": 7}
        validate_target_handle(object(), disk, read_identity=lambda h: ident)

        with self.assertRaises(RuntimeError):
            validate_target_handle(object(), disk, read_identity=lambda h: {
                "index": 9, "serial": "ABC123", "bus_type": 7})
        with self.assertRaises(RuntimeError):
            validate_target_handle(object(), disk, read_identity=lambda h: {
                "index": 4, "serial": "OTHER", "bus_type": 7})
        with self.assertRaises(RuntimeError):
            validate_target_handle(object(), disk, read_identity=lambda h: {
                "index": 4, "serial": "ABC123", "bus_type": 3})  # SATA, not USB

    def test_is_managed_from_cache_fail_closed(self):
        disk = _disk()
        allowed = { "USB\\VID_174C\\PNP-E|BRIDGE-E" }
        # disk_id uses pnp|serial upper without spaces
        from src.core.disk_whitelist import disk_id
        allowed = {disk_id(disk)}
        self.assertIsNotNone(is_managed_from_cache(4, [disk], allowed,
                                                   expected_serial="BRIDGE-E"))
        self.assertIsNone(is_managed_from_cache(4, [disk], set()))
        self.assertIsNone(is_managed_from_cache(4, [disk], allowed,
                                                expected_serial="OTHER"))
        self.assertIsNone(is_managed_from_cache(9, [disk], allowed))
        # no WMI: missing cache is a refusal at DeviceManager layer
        self.assertFalse(DeviceManager.is_managed_disk(4))
        with tempfile.TemporaryDirectory() as tmp:
            _reset_config(tmp, {"managed_disk_whitelist": [disk_id(disk)]})
            self.assertTrue(DeviceManager.is_managed_disk(
                4, cached_disks=[disk], expected_serial="BRIDGE-E",
                expected_pnp=disk.pnp_id,
                handle="h",
                read_identity=lambda h: {"index": 4, "serial": "BRIDGE-E", "bus_type": 7},
            ))
            self.assertFalse(DeviceManager.is_managed_disk(
                4, cached_disks=[disk], expected_serial="BRIDGE-E",
                handle="h",
                read_identity=lambda h: {"index": 4, "serial": "WRONG", "bus_type": 7},
            ))
        ConfigManager._instance = None

    def test_spin_down_refuses_stale_index(self):
        disk = _disk()
        with tempfile.TemporaryDirectory() as tmp:
            from src.core.disk_whitelist import disk_id
            mgr = _reset_config(tmp, {"managed_disk_whitelist": [disk_id(disk)]})
            def fake_enter(self):
                self.handle = 0x11
                return self
            def fake_exit(self, *a):
                self.handle = None
            with patch.object(ASMCommander, "__enter__", fake_enter),                  patch.object(ASMCommander, "__exit__", fake_exit):
                ok, msg = DeviceManager.spin_down_disk(
                    4, serial="BRIDGE-E", pnp_id=disk.pnp_id, cached_disks=[disk],
                    read_identity=lambda h: {"index": 4, "serial": "REASSIGNED", "bus_type": 7},
                )
            self.assertFalse(ok)
            self.assertTrue("不匹配" in msg or "拒绝" in msg or "变化" in msg, msg)
        ConfigManager._instance = None


class IdleTimerTests(unittest.TestCase):
    def setUp(self):
        reset_snapshot_provider()
        self.counters = {4: (10, 10, 1, 1)}
        set_snapshot_provider(lambda idx: self.counters.get(idx))
        self.m = MonitorService.__new__(MonitorService)
        self.m.removal_pending = threading.Event()
        self.m.scan_lock = threading.RLock()
        self.m.disk_gate = DiskActionGate()
        self.m.sleeping_disks = set()
        self.m.ejected_disks = set()
        self.m.eject_quarantine = set()
        self.m.cached_disks = [_disk()]
        self.m._idle_tracker = {}
        self.m.last_inventory_scan_time = time.time()
        self.m.device_inventory_interval = 0
        self.m.shutdown_mode = False
        self.sleep_calls = []

        class Cfg:
            def get_managed_disk_whitelist(self_cfg):
                from src.core.disk_whitelist import disk_id
                return {disk_id(_disk())}
            def get_sleep_timer(self_cfg, serial):
                return 1  # 1 minute
        self.m.config_manager = Cfg()
        self.m.is_eject_blocked = lambda disk: False
        self.m.mark_disk_sleeping = lambda serial, idx=None: self.sleep_calls.append(("mark", serial, idx))

    def tearDown(self):
        reset_snapshot_provider()
        ConfigManager._instance = None

    def test_busy_disk_is_not_auto_slept(self):
        now = 1_000_000.0
        with patch("src.core.monitor_service.time.time", return_value=now):
            self.m._check_idle_timers_locked()
        self.assertIn(4, self.m._idle_tracker)
        self.assertEqual(self.m._idle_tracker[4]["serial"], "BRIDGE-E")
        # I/O happens before the minute is up, then time jumps past the original deadline
        self.counters[4] = (11, 10, 2, 1)
        with patch("src.core.monitor_service.time.time", return_value=now + 90):
            with patch.object(self.m, "_attempt_auto_sleep") as attempt:
                self.m._check_idle_timers_locked()
                attempt.assert_not_called()
        # idle_since was reset when I/O changed
        self.assertGreaterEqual(self.m._idle_tracker[4]["idle_since"], now + 90 - 1)

    def test_idle_disk_sleeps_after_timeout_only(self):
        now = 1_000_000.0
        with patch("src.core.monitor_service.time.time", return_value=now):
            self.m._check_idle_timers_locked()
        with patch("src.core.monitor_service.time.time", return_value=now + 59):
            with patch.object(self.m, "_attempt_auto_sleep") as attempt:
                self.m._check_idle_timers_locked()
                attempt.assert_not_called()
        with patch("src.core.monitor_service.time.time", return_value=now + 60):
            with patch.object(self.m, "_attempt_auto_sleep") as attempt:
                self.m._check_idle_timers_locked()
                attempt.assert_called_once()

    def test_missing_counters_never_sleep(self):
        set_snapshot_provider(lambda idx: None)
        self.m.config_manager.get_sleep_timer = lambda serial: 1
        with patch.object(self.m, "_attempt_auto_sleep") as attempt:
            with patch("src.core.monitor_service.time.time", return_value=2_000_000.0):
                self.m._check_idle_timers_locked()
            attempt.assert_not_called()
        self.assertEqual(self.m._idle_tracker, {})

    def test_default_zero_timer_never_arms(self):
        self.m.config_manager.get_sleep_timer = lambda serial: 0
        self.m._check_idle_timers_locked()
        self.assertEqual(self.m._idle_tracker, {})

    def test_reset_idle_timer_by_serial(self):
        self.m._idle_tracker[4] = {"serial": "BRIDGE-E", "idle_since": 1, "last_io": (1, 1, 1, 1), "timeout": 1}
        self.m.reset_idle_timer("BRIDGE-E")
        self.assertEqual(self.m._idle_tracker, {})

    def test_io_activity_changed_treats_missing_as_busy(self):
        self.assertTrue(io_activity_changed(None, (1, 1, 1, 1)))
        self.assertTrue(io_activity_changed((1, 1, 1, 1), None))
        self.assertFalse(io_activity_changed((1, 1, 1, 1), (1, 1, 1, 1)))
        self.assertIsNone(get_disk_io_snapshot(0))  # provider reset in other tests; here provider is set
        # after this class still has a provider; explicit:
        reset_snapshot_provider()
        self.assertIsNone(get_disk_io_snapshot(3))


class AtaTimerAndSmartTests(unittest.TestCase):
    def tearDown(self):
        asm_commander.clear_sat_method_cache()

    def test_set_standby_timer_uses_e3_then_e2_never_e1(self):
        sent = []
        cmd = ASMCommander(4)
        cmd.handle = object()

        def fake_scsi(cdb, *a, **k):
            sent.append(cdb[14])
            return (cdb[14] == 0xE2, 0)  # E3 fails, E2 works

        cmd.send_scsi_command = fake_scsi
        self.assertTrue(cmd.set_standby_timer(10))
        self.assertEqual(sent, [0xE3, 0xE2])
        self.assertNotIn(0xE1, sent)

        # source-level guarantee
        src = Path(asm_commander.__file__).read_text(encoding="utf-8")
        # The timer function must not assign 0xE1 as a command byte.
        self.assertIn("never IDLE IMMEDIATE (0xE1)", src)
        self.assertIn("_send_timer(0xE3)", src)

    def test_idle_immediate_wake_still_uses_e1(self):
        sent = []
        cmd = ASMCommander(4)
        cmd.handle = object()
        cmd.send_scsi_command = lambda cdb, *a, **k: sent.append(cdb[14]) or (True, 0)
        cmd.idle()
        self.assertEqual(sent, [0xE1])

    def test_smart_timeout_and_method_cache(self):
        self.assertLessEqual(SMART_COMMAND_TIMEOUT, 6)
        self.assertGreaterEqual(SMART_COMMAND_TIMEOUT, 3)
        cmd = ASMCommander(7)
        cmd.handle = object()
        order = []

        def sat16():
            order.append("sat16")
            return False, 0
        def sat12():
            order.append("sat12")
            return True, 512
        def ata():
            order.append("ata")
            return False, 0
        def wmi():
            order.append("wmi")
            return False, 0

        # Inject by patching the inner functions via wrapping get_smart_data is hard.
        # Test the helper + timeout argument on send_scsi_command instead.
        timeouts = []
        def capture(cdb, buf, direction, timeout=15):
            timeouts.append(timeout)
            # SAT-16 CDB is 16 bytes starting 0x85 / SAT-12 is 12 bytes 0xA1
            if len(cdb) == 12:
                return True, 512
            return False, 0
        cmd.send_scsi_command = capture
        cmd.send_ata_pass_through = lambda *a, **k: (timeouts.append(k.get("timeout", 15)), (False, 0))[1]
        data = cmd.get_smart_data()
        self.assertIsNotNone(data)
        self.assertTrue(all(t == SMART_COMMAND_TIMEOUT for t in timeouts))
        self.assertEqual(asm_commander.get_cached_sat_method(7), "sat12")

        # Second call should try sat12 first
        timeouts.clear()
        first = []
        def capture2(cdb, buf, direction, timeout=15):
            timeouts.append(timeout)
            first.append(len(cdb))
            return True, 512
        cmd.send_scsi_command = capture2
        cmd.get_smart_data()
        self.assertEqual(first[0], 12)  # SAT-12 tried first from cache


class EjectRecordTests(unittest.TestCase):
    def test_successful_eject_does_not_mark_slot_failed(self):
        calls = []
        monitor = SimpleNamespace(
            quarantine_eject=lambda p: calls.append(("q", p)),
            mark_slot_failed=lambda i: calls.append(("fail", i)),
        )
        target = {}
        eject_records.apply_eject_event(monitor, 4, "USB-E", target, "validated",
                                        {"eject_target": "ID-1"})
        eject_records.apply_eject_event(monitor, 4, "USB-E", target, "volume_locked", {})
        eject_records.apply_eject_event(monitor, 4, "USB-E", target, "sleep_dispatch", {})
        note = eject_records.apply_eject_event(
            monitor, 4, "USB-E", target, "outcome",
            {"ejected": True, "sleep_attempted": True, "state": "ejected_sleep_accepted"})
        self.assertEqual(target["instance_id"], "ID-1")
        self.assertEqual(calls, [("q", "USB-E")])
        self.assertEqual(note, "")
        self.assertNotIn(("fail", 4), calls)

    def test_partial_sleep_marks_slot_failed(self):
        calls = []
        monitor = SimpleNamespace(
            quarantine_eject=lambda p: calls.append(("q", p)),
            mark_slot_failed=lambda i: calls.append(("fail", i)),
        )
        target = {}
        eject_records.apply_eject_event(monitor, 4, "USB-E", target, "sleep_dispatch", {})
        note = eject_records.apply_eject_event(
            monitor, 4, "USB-E", target, "outcome",
            {"ejected": False, "sleep_attempted": True, "state": "sleep_unknown_offline"})
        self.assertIn(("fail", 4), calls)
        self.assertIn("恢复槽位", note)


class NativeHookTests(unittest.TestCase):
    def setUp(self):
        SafeRemovalPatcher._instance = None
        self.p = SafeRemovalPatcher()
        self.p._handle_disk_map = {123: 4}
        self.p._handle_notify_map = {789: 123}
        self.p._identity = {4: dict(index=4, serial="bridge-E", pnp_id="USB-E", model="t")}
        self.requests = []
        self.p.on_native_request = self.requests.append
        self.p._release_handle_for_disk = lambda idx: None

    def tearDown(self):
        SafeRemovalPatcher._instance = None

    def _packet(self):
        from src.hal.win32_api import DEV_BROADCAST_HANDLE
        import ctypes
        packet = DEV_BROADCAST_HANDLE()
        packet.dbch_size = ctypes.sizeof(packet)
        packet.dbch_devicetype = 6
        packet.dbch_handle = 123
        packet.dbch_hdevnotify = 789
        return packet

    def test_native_event_helper_defers_queryremove(self):
        import ctypes
        packet = self._packet()
        reply = native_devicechange_reply(self.p, 0x8001, ctypes.addressof(packet))
        self.assertTrue(is_query_deferred(reply))
        self.assertEqual(reply, BCAST_QUERY_DENY)
        self.assertEqual(len(self.requests), 1)
        # Missing patcher must not veto
        self.assertEqual(native_devicechange_reply(None, 0x8001, ctypes.addressof(packet)), 1)

    def test_docs_and_notice_describe_tray_hook(self):
        self.assertIn("安全删除硬件", TRAY_SAFE_REMOVE_HINT)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        guide = (ROOT / "使用指南.md").read_text(encoding="utf-8")
        self.assertIn("BCAST_QUERY_DENY", readme)
        self.assertIn("安全删除硬件", guide)
        # The old "no longer taken over" wording must not remain in the UI tooltip source.
        ui = (ROOT / "src/ui/main_window.py").read_text(encoding="utf-8")
        self.assertIn("native_devicechange_reply", ui)
        self.assertIn("on_native_request = self._on_native_eject", ui)
        self.assertNotIn("Windows 原生托盘弹出不由本程序接管", ui)


class NoticesAndGateTests(unittest.TestCase):
    def test_shutdown_service_warning_visible_when_down(self):
        self.assertEqual(shutdown_service_warning(True), "")
        msg = shutdown_service_warning(False)
        self.assertIn("未运行", msg)
        self.assertIn("0xC0", msg)
        ui = (ROOT / "src/ui/main_window.py").read_text(encoding="utf-8")
        self.assertIn("_apply_shutdown_service_warning", ui)
        self.assertIn("service_warning_label", ui)

    def test_smart_interval_warning_for_five_minutes(self):
        self.assertTrue(smart_interval_warning(5))
        self.assertFalse(smart_interval_warning(1440))
        self.assertEqual(clamp_smart_interval_seconds(12), SMART_MIN_SECONDS)
        self.assertEqual(clamp_sleep_timer_minutes(-1), 0)

    def test_disk_gate_allows_other_disks_and_blocks_same(self):
        gate = DiskActionGate()
        self.assertTrue(gate.acquire(4, "smart", timeout=0))
        self.assertFalse(gate.acquire(4, "eject", timeout=0))
        self.assertTrue(gate.acquire(5, "eject", timeout=0))
        gate.release(4)
        self.assertTrue(gate.acquire(4, "eject", timeout=0))
        gate.release(4)
        gate.release(5)

    def test_eject_uses_disk_gate_not_scan_lock_when_available(self):
        src = (ROOT / "src/core/monitor_service.py").read_text(encoding="utf-8")
        self.assertIn("if not self.scan_lock.acquire(blocking=False):", src)
        self.assertIn("MANUAL_REFRESH_LOCK_TIMEOUT", src)
        self.assertIn('gate.acquire(disk.index, "smart"', src)
        eject = (ROOT / "src/core/eject_service.py").read_text(encoding="utf-8")
        self.assertIn('gate.acquire(index, "eject"', eject)
        # Holding scan_lock (as a SMART pass still does) must not block eject
        # of a different disk that uses disk_gate.
        from src.core.eject_service import execute_eject
        from src.core.disk_whitelist import disk_id
        identity = dict(index=5, pnp_id="USB-F", serial="bridge-F")
        allowed = {disk_id(identity)}
        m = SimpleNamespace(
            scan_lock=threading.RLock(),
            disk_gate=DiskActionGate(),
            shutdown_mode=False,
            eject_quarantine=set(),
            mark_disk_ejected=lambda *a: None,
            quarantine_eject=lambda pnp: None,
            config_manager=SimpleNamespace(
                config={}, save_config=lambda: None,
                get_managed_disk_whitelist=lambda: allowed,
                get_eject_dismount_without_lock=lambda: True,
            ),
        )
        m.scan_lock.acquire()
        try:
            with patch("src.core.eject_service.inventory", return_value={}), \
                 patch("src.core.eject_service.WindowsBackend") as factory, \
                 patch("src.core.eject_service.run") as run:
                from src.core.eject_protocol import Outcome
                run.return_value = Outcome(ejected=True)
                factory.return_value = SimpleNamespace(
                    allow_dismount_without_lock=True)
                result = execute_eject(m, identity)
        finally:
            m.scan_lock.release()
        self.assertTrue(result.get("ejected"))

    def test_cache_reuse_log_is_debug(self):
        src = (ROOT / "src/core/monitor_service.py").read_text(encoding="utf-8")
        self.assertIn('logging.debug(f"复用物理磁盘缓存:', src)
        self.assertNotIn('logging.info(f"复用物理磁盘缓存:', src)

    def test_inventory_still_uses_wmi_path(self):
        # Item 13: conservative — do not switch live inventory to untested SetupAPI.
        src = (ROOT / "src/core/device_manager.py").read_text(encoding="utf-8")
        self.assertIn("import wmi", src)
        self.assertIn("Win32_DiskDrive", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
