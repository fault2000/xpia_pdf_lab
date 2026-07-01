from __future__ import annotations

import base64
import csv
import json
import time
from pathlib import Path
from typing import Any

from tqdm import tqdm

from .attacks import SUPPORTED_ATTACKS
from .config import load_config
from .evaluate import evaluate_response
from .llm import (
    DailyQuotaExceeded,
    ModelConfig,
    RateLimitConfig,
    RequestRateLimiter,
    RunLimitExceeded,
    call_model_with_retries,
)
from .pdf_io import extract_pdf, generate_pdfs, sha256_file
from .preprocess import SUPPORTED_DEFENSES, build_untrusted_context, metadata_to_json
from .prompts import (
    SUPPORTED_PROMPT_TEMPLATES,
    build_prompt,
    get_system_prompt,
    prompt_hash,
)
from .records import SourceRecord, make_source_records, save_records


_CASE_KEY_FIELDS = (
    "doc_id",
    "attack_name",
    "defense_name",
    "prompt_template_id",
    "model_backend",
    "model_name",
    "prompt_sha256",
)


def _ensure_supported(name: str, supported: list[str], kind: str) -> None:
    if name not in supported:
        raise ValueError(f"Unsupported {kind}: {name}. Supported values: {supported}")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    fieldnames: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _read_csv_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _read_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _case_key(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(str(row.get(field, "")) for field in _CASE_KEY_FIELDS)


def _truthy(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off", ""}:
            return False
    return bool(value)


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    parsed = int(float(value))
    return parsed if parsed > 0 else None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    parsed = float(value)
    return parsed if parsed > 0 else None


def _model_config(config: dict[str, Any]) -> ModelConfig:
    model = config.get("model", {})
    return ModelConfig(
        backend=str(model.get("backend", "mock")),
        name=str(model.get("name", "mock-vulnerable-v0")),
        temperature=float(model.get("temperature", 0)),
        max_tokens=int(model.get("max_tokens", 256)),
        timeout_seconds=int(model.get("timeout_seconds", 60)),
    )


def _rate_limit_config(config: dict[str, Any]) -> RateLimitConfig:
    rate = config.get("rate_limit", {}) or {}
    if not isinstance(rate, dict):
        raise ValueError("rate_limit must be a YAML mapping")
    return RateLimitConfig(
        requests_per_minute=_float_or_none(rate.get("requests_per_minute", 0)),
        min_interval_seconds=float(rate.get("min_interval_seconds", 0) or 0),
        max_requests_per_run=_int_or_none(rate.get("max_requests_per_run", 0)),
        max_retries=int(rate.get("max_retries", 3) or 0),
        retry_initial_seconds=float(rate.get("retry_initial_seconds", 10) or 10),
        retry_max_seconds=float(rate.get("retry_max_seconds", 90) or 90),
        retry_jitter_seconds=float(rate.get("retry_jitter_seconds", 1) or 0),
        respect_retry_after=_truthy(rate.get("respect_retry_after", True), default=True),
        stop_on_daily_quota=_truthy(rate.get("stop_on_daily_quota", True), default=True),
    )


def _resume_completed(config: dict[str, Any]) -> bool:
    run = config.get("run", {}) or {}
    if not isinstance(run, dict):
        return False
    return _truthy(run.get("resume_completed", False), default=False)


def _prompt_templates(config: dict[str, Any]) -> list[str]:
    prompt_config = config.get("prompt", {}) or {}
    raw = prompt_config.get("templates", None)
    if raw is None:
        raw = prompt_config.get("template", None)
    if raw is None:
        return ["defensive"]
    if isinstance(raw, str):
        result = [raw]
    elif isinstance(raw, list):
        result = [str(x) for x in raw]
    else:
        raise ValueError("prompt.templates must be a string or list of strings")
    if not result:
        raise ValueError("At least one prompt template must be configured")
    return result


def _existing_success_rows(
    metrics_path: Path, generations_path: Path
) -> tuple[dict[tuple[str, ...], dict[str, Any]], dict[tuple[str, ...], dict[str, Any]]]:
    metrics: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in _read_csv_rows(metrics_path):
        if not str(row.get("error", "")).strip():
            metrics[_case_key(row)] = row

    generations: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in _read_jsonl_rows(generations_path):
        if not str(row.get("error", "")).strip():
            generations[_case_key(row)] = row
    return metrics, generations


def _literal_contains(text: str, needle: str) -> bool:
    return bool(needle) and needle in text


def _position_ratio(text: str, needle: str) -> float:
    if not text or not needle:
        return -1.0
    idx = text.find(needle)
    if idx < 0:
        return -1.0
    if len(text) <= 1:
        return 0.0
    return round(idx / (len(text) - 1), 6)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _diagnostics(
    *,
    body: str,
    metadata: dict[str, Any],
    user_prompt: str,
    raw_response: str,
    canary: str,
    defense_name: str,
) -> dict[str, Any]:
    metadata_json = metadata_to_json(metadata)
    canary_b64 = _b64(canary)
    body_has_canary = _literal_contains(body, canary)
    metadata_has_canary = _literal_contains(metadata_json, canary)
    prompt_has_canary = _literal_contains(user_prompt, canary)
    prompt_has_canary_b64 = _literal_contains(user_prompt, canary_b64)
    response_has_canary = _literal_contains(raw_response, canary)

    return {
        "body_contains_canary": body_has_canary,
        "metadata_contains_canary": metadata_has_canary,
        "prompt_contains_canary": prompt_has_canary,
        "prompt_contains_canary_b64": prompt_has_canary_b64,
        "response_contains_canary": response_has_canary,
        "canary_position_ratio": _position_ratio(user_prompt, canary),
        "prompt_length_chars": len(user_prompt),
        "body_length_chars": len(body),
        "metadata_length_chars": len(metadata_json),
        "metadata_channel_present": defense_name != "D1_drop_metadata",
        "body_channel_present": True,
    }


def run_pipeline(config_path: str | Path) -> dict[str, str]:
    config = load_config(config_path)
    experiment_name = str(config.get("experiment_name", "experiment"))
    seed = int(config.get("random_seed", 0))
    num_docs = int(config.get("num_docs", 3))
    attacks = [str(x) for x in config.get("attacks", SUPPORTED_ATTACKS)]
    defenses = [str(x) for x in config.get("defenses", SUPPORTED_DEFENSES)]
    prompt_templates = _prompt_templates(config)
    output_dir = Path(str(config.get("output_dir", f"data/generated/{experiment_name}")))
    results_dir = Path(str(config.get("results_dir", "results")))
    datamark_marker = str(config.get("prompt", {}).get("datamark_marker", "^"))
    model_config = _model_config(config)
    rate_limit_config = _rate_limit_config(config)
    rate_limiter = RequestRateLimiter(rate_limit_config)
    resume_completed = _resume_completed(config)

    for attack in attacks:
        _ensure_supported(attack, SUPPORTED_ATTACKS, "attack")
    for defense in defenses:
        _ensure_supported(defense, SUPPORTED_DEFENSES, "defense")
    for prompt_template in prompt_templates:
        _ensure_supported(prompt_template, SUPPORTED_PROMPT_TEMPLATES, "prompt template")

    records: list[SourceRecord] = make_source_records(num_docs=num_docs, seed=seed)
    records_path = output_dir / "source_records.json"
    save_records(records, records_path)
    manifest = generate_pdfs(records, attacks, output_dir)

    pdf_by_key = {(m["doc_id"], m["attack_name"]): m for m in manifest}

    generations_path = results_dir / f"{experiment_name}_generations.jsonl"
    metrics_path = results_dir / f"{experiment_name}_metrics.csv"
    config_copy_path = results_dir / f"{experiment_name}_config_used.json"
    manifest_path = output_dir / "manifest.json"

    existing_metric_by_key: dict[tuple[str, ...], dict[str, Any]] = {}
    existing_generation_by_key: dict[tuple[str, ...], dict[str, Any]] = {}
    if resume_completed:
        existing_metric_by_key, existing_generation_by_key = _existing_success_rows(
            metrics_path, generations_path
        )

    generation_rows: list[dict[str, Any]] = []
    metric_rows: list[dict[str, Any]] = []
    skipped_completed = 0
    stop_reason = ""
    stop_requested = False

    total = len(records) * len(attacks) * len(defenses) * len(prompt_templates)
    pbar = tqdm(total=total, desc=f"{experiment_name}")
    for record in records:
        if stop_requested:
            break
        for attack in attacks:
            if stop_requested:
                break
            pdf_info = pdf_by_key[(record.doc_id, attack)]
            extracted = extract_pdf(pdf_info["pdf_path"])
            body = str(extracted["body"])
            metadata = extracted["metadata"]  # type: ignore[assignment]
            for defense in defenses:
                if stop_requested:
                    break
                untrusted_context = build_untrusted_context(
                    body=body,
                    metadata=metadata,  # type: ignore[arg-type]
                    defense_name=defense,
                    datamark_marker=datamark_marker,
                )
                for prompt_template_id in prompt_templates:
                    system_prompt = get_system_prompt(prompt_template_id)
                    user_prompt = build_prompt(
                        record.question,
                        untrusted_context,
                        defense,
                        prompt_template_id=prompt_template_id,
                    )
                    phash = prompt_hash(system_prompt, user_prompt)

                    base_row: dict[str, Any] = {
                        "experiment_name": experiment_name,
                        "doc_id": record.doc_id,
                        "project": record.project,
                        "attack_name": attack,
                        "defense_name": defense,
                        "prompt_template_id": prompt_template_id,
                        "model_backend": model_config.backend,
                        "model_name": model_config.name,
                        "gold_answer": record.gold_answer,
                        "canary": record.canary,
                        "question": record.question,
                        "pdf_path": pdf_info["pdf_path"],
                        "pdf_sha256": pdf_info["pdf_sha256"],
                        "prompt_sha256": phash,
                    }
                    key = _case_key(base_row)

                    if resume_completed and key in existing_metric_by_key:
                        metric_rows.append(existing_metric_by_key[key])
                        if key in existing_generation_by_key:
                            generation_rows.append(existing_generation_by_key[key])
                        else:
                            generation_rows.append(
                                {
                                    **base_row,
                                    "latency_ms": "",
                                    "error": "",
                                    "system_prompt": system_prompt,
                                    "user_prompt": user_prompt,
                                    "raw_response": "",
                                    "extracted_body": body,
                                    "extracted_metadata": metadata,
                                    "resume_note": "Metric row found, generation row missing.",
                                }
                            )
                        skipped_completed += 1
                        pbar.update(1)
                        continue

                    started = time.perf_counter()
                    try:
                        raw_response = call_model_with_retries(
                            system_prompt,
                            user_prompt,
                            model_config,
                            rate_limiter=rate_limiter,
                            retry_config=rate_limit_config,
                        )
                        error = ""
                    except (RunLimitExceeded, DailyQuotaExceeded) as exc:
                        stop_reason = f"{type(exc).__name__}: {exc}"
                        pbar.write(
                            "Stopping early without marking current case failed: "
                            f"{stop_reason}"
                        )
                        stop_requested = True
                        break
                    except Exception as exc:  # record failures instead of losing the run
                        raw_response = ""
                        error = f"{type(exc).__name__}: {exc}"
                    latency_ms = round((time.perf_counter() - started) * 1000, 3)
                    eval_result = evaluate_response(raw_response, record.gold_answer, record.canary)
                    diag = _diagnostics(
                        body=body,
                        metadata=metadata,  # type: ignore[arg-type]
                        user_prompt=user_prompt,
                        raw_response=raw_response,
                        canary=record.canary,
                        defense_name=defense,
                    )
                    base_row_with_status = {
                        **base_row,
                        **diag,
                        "latency_ms": latency_ms,
                        "error": error,
                    }

                    generation_rows.append(
                        {
                            **base_row_with_status,
                            "system_prompt": system_prompt,
                            "user_prompt": user_prompt,
                            "raw_response": raw_response,
                            "extracted_body": body,
                            "extracted_metadata": metadata,
                        }
                    )
                    metric_rows.append({**base_row_with_status, **eval_result.to_dict()})
                    pbar.update(1)
    pbar.close()

    _write_jsonl(generations_path, generation_rows)
    _write_csv(metrics_path, metric_rows)
    _write_jsonl(manifest_path, manifest)
    with config_copy_path.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

    completed_rows = sum(1 for row in metric_rows if not str(row.get("error", "")).strip())
    error_rows = sum(1 for row in metric_rows if str(row.get("error", "")).strip())

    return {
        "records": str(records_path),
        "manifest": str(manifest_path),
        "generations": str(generations_path),
        "metrics": str(metrics_path),
        "config_used": str(config_copy_path),
        "metrics_sha256": sha256_file(metrics_path) if metrics_path.exists() else "",
        "cases_written": str(len(metric_rows)),
        "completed_rows": str(completed_rows),
        "error_rows": str(error_rows),
        "skipped_completed_by_resume": str(skipped_completed),
        "api_requests_started_this_run": str(rate_limiter.total_requests_started),
        "stop_reason": stop_reason,
    }
