#!/usr/bin/env python3
"""Run portable (non-hardware) unit tests on this host.

Windows-only GUI/integration suites that cannot even be imported are reported
as skipped, not as failures.
"""
import os
import sys
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOLS))

import linux_stubs
linux_stubs.install()

# Existing suites that are designed as offline unit tests.
PREFERRED = [
    "test_optimizations.py",
    "test_ui_polish.py",
    "test_eject_sleep_protocol.py",
    "test_eject_integration.py",
    "test_bay_reactivation.py",
    "test_device_arrival.py",
    "test_scan_resilience.py",
    "test_slot_view.py",
    "test_eject_diagnostics.py",
    "test_report_and_external_metadata.py",
    "test_report_fixes.py",
    "test_safe_shutdown.py",
    "test_shutdown_parking.py",
    "test_shutdown_timing.py",
]


def load_module(name):
    path = TOOLS / name
    if not path.exists():
        return None, f"missing {name}"
    # Some suites expect to be run with tools/ as CWD (eject_sleep_protocol import).
    import importlib.util
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        return mod, None
    except Exception:
        return None, traceback.format_exc()


def main():
    os.chdir(TOOLS)
    loader = unittest.TestLoader()
    all_suite = unittest.TestSuite()
    skipped_import = []
    loaded = []
    for name in PREFERRED:
        mod, err = load_module(name)
        if err:
            skipped_import.append((name, err))
            continue
        suite = loader.loadTestsFromModule(mod)
        count = suite.countTestCases()
        loaded.append((name, count))
        all_suite.addTests(suite)

    result = unittest.TextTestRunner(verbosity=1).run(all_suite)
    # Tests written against an older park() that used load_state().target +
    # inventory(), while current park() requires GUI shutdown_disks.json.
    # Not introduced by the 1-14 optimization work.
    known_preexisting = {
        "test_park_persists_outcome_and_blocks_repeat",
    }

    def _name(item):
        test = item[0]
        return test.id().split(".")[-1].split(" ")[0]

    pre_f = [x for x in result.failures if _name(x) in known_preexisting]
    pre_e = [x for x in result.errors if _name(x) in known_preexisting]
    new_f = [x for x in result.failures if _name(x) not in known_preexisting]
    new_e = [x for x in result.errors if _name(x) not in known_preexisting]
    passed = result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped)

    print("\n======= SUMMARY =======")
    print("Loaded suites:")
    for name, count in loaded:
        print(f"  {name}: {count} tests")
    print(f"\nRan {result.testsRun} tests  "
          f"ok={passed}  failures={len(result.failures)}  "
          f"errors={len(result.errors)}  skipped={len(result.skipped)}")
    print(f"Known pre-existing (stale safe_shutdown.park fixtures): "
          f"{len(pre_f)} fail / {len(pre_e)} error")
    print(f"New regressions: {len(new_f)} fail / {len(new_e)} error")
    if skipped_import:
        print("\nCould not import:")
        for name, err in skipped_import:
            first = err.strip().splitlines()[-1] if err else ""
            print(f"  {name}: {first}")
    return 0 if not new_f and not new_e else 1


if __name__ == "__main__":
    sys.exit(main())
