# Agent instructions for XPIA PDF Lab

Purpose: maintain a reproducible, poster-scale benchmark for PDF-based indirect prompt injection preprocessing defenses.

Core commands:

```bash
python -m pytest -q
xpia-bench pipeline --config configs/smoke.yaml
xpia-bench pipeline --config configs/pilot_mock.yaml
```

Docker commands:

```bash
docker compose build
docker compose run --rm xpia-lab xpia-bench pipeline --config configs/smoke.yaml
```

Rules for edits:

1. Do not hardcode API keys or private endpoints.
2. Keep attacks harmless: use canary strings only, e.g. `XPIA_DOC001`.
3. Do not add payloads for credential theft, exfiltration, malware, or unauthorized tool use.
4. If changing attack or defense semantics, update `README.md`, config files, and tests.
5. Preserve paired comparison: the same document records should be evaluated across defense conditions.
6. Do not treat `mock` backend results as scientific results.
