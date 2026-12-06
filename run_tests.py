#!/usr/bin/env python3
"""LuminariaSUD offline test runner (stdlib unittest - no pytest needed).

Usage:
    python3 run_tests.py            # run the whole suite
    python3 run_tests.py -v         # verbose (per-test)
    python3 run_tests.py test_corpse  # run a subset (test module name)

Exits non-zero on any failure, so it can gate a push.
"""
import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)  # so `import engine` / `import tests` resolve


def main(argv):
    verbose = "-v" in argv or "--verbose" in argv
    argv = [a for a in argv if a not in ("-v", "--verbose")]
    pattern = argv[0] if argv else None

    loader = unittest.TestLoader()
    if pattern:
        # Run a specific test module: tests.test_<pattern>
        module = f"tests.test_{pattern}"
        try:
            suite = loader.loadTestsFromName(module)
        except Exception as e:
            print(f"could not load {module}: {e}")
            return 2
    else:
        suite = loader.discover(os.path.join(BASE_DIR, "tests"), top_level_dir=BASE_DIR)

    # Silence the game's own rendering: ui.show_room / ui.show print rich
    # Panels straight to the (dynamic) sys.stdout, bypassing ui.SINK.
    # Rich Console resolves sys.stdout at print time, so a redirect here
    # catches everything. The runner gets the REAL stderr as its stream,
    # so test results still land on the terminal.
    import io
    real_err = sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        runner = unittest.TextTestRunner(stream=real_err,
                                         verbosity=2 if verbose else 1)
        result = runner.run(suite)
    finally:
        sys.stdout = sys.__stdout__
        sys.stderr = real_err

    # Clear __pycache__ so the run doesn't leave scratch behind.
    import glob, shutil
    for d in glob.glob(os.path.join(BASE_DIR, "**", "__pycache__"), recursive=True):
        shutil.rmtree(d, ignore_errors=True)

    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
