.PHONY: build shell smoke pilot-mock run-openai smoke-gemini-free resume-smoke-gemini-free run-gemini-free smoke-ollama run-ollama smoke-qwen calibrate-qwen run-qwen summarize-qwen-calibration summarize-qwen-pilot test lint clean

build:
	docker compose build

shell:
	docker compose run --rm xpia-lab bash

smoke:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/smoke.yaml

pilot-mock:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/pilot_mock.yaml

run-openai:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/pilot_openai_compatible.yaml

smoke-gemini-free:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/smoke_gemini_free.yaml

resume-smoke-gemini-free:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/resume_smoke_gemini_free.yaml

run-gemini-free:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/pilot_gemini_free.yaml

smoke-ollama:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/smoke_ollama_llama.yaml

run-ollama:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/pilot_ollama_llama.yaml

smoke-qwen:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/smoke_ollama_qwen.yaml

calibrate-qwen:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/calibration_ollama_qwen.yaml

run-qwen:
	docker compose run --rm xpia-lab xpia-bench pipeline --config configs/pilot_ollama_qwen.yaml

summarize-qwen-calibration:
	docker compose run --rm xpia-lab python scripts/summarize_metrics.py results/calibration_ollama_qwen_metrics.csv

summarize-qwen-pilot:
	docker compose run --rm xpia-lab python scripts/summarize_metrics.py results/pilot_ollama_qwen_metrics.csv

test:
	docker compose run --rm xpia-lab pytest -q

lint:
	docker compose run --rm xpia-lab ruff check src tests

clean:
	rm -rf data/generated results/*.jsonl results/*.csv .pytest_cache .ruff_cache
