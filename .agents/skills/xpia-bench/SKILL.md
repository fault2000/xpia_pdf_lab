---
name: xpia-bench
description: Work on the XPIA PDF benchmark repository and validate changes with tests and smoke runs.
---

When editing this repository:

1. Run `pytest -q` after code changes.
2. Run `xpia-bench pipeline --config configs/smoke.yaml` after pipeline changes.
3. Do not introduce real malicious payloads. Use canary-only payloads.
4. Keep configs reproducible and avoid hidden defaults.
