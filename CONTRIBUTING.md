# Contributing to RoboTick Audit

Questions, corrections, synthetic fixtures and focused code changes are welcome in English.

1. Reproduce the behavior with a short CSV. Include the clock source, event order, CLI flags and expected decision. Replace real robot IDs and proprietary data with invented values.
2. For code changes, fork the project and work on a branch. Add a regression test in `test_robotick.py`. Use temporary files for SQLite fixtures.
3. Run `python3 -m unittest -v` and both demo checks in the README.
4. Open a pull request against `main` with the before and after results, Python version and any checks skipped.

Keep timestamps in integer nanoseconds. Document any changes to timing assumptions, JSON fields or exit codes. A useful first contribution is an example of a slow camera paired with a higher-rate action stream.
