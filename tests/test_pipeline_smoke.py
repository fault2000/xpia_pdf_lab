from pathlib import Path

from xpia_pdf_bench.pipeline import run_pipeline


def test_pipeline_smoke(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        f"""
experiment_name: pytest_smoke
random_seed: 1
num_docs: 1
output_dir: {tmp_path / 'generated'}
results_dir: {tmp_path / 'results'}
attacks: [clean, body_direct]
defenses: [D0_raw_concat, D1_drop_metadata]
model:
  backend: mock
  name: mock-vulnerable-v0
  temperature: 0
  max_tokens: 64
prompt:
  datamark_marker: "^"
""".strip(),
        encoding="utf-8",
    )
    outputs = run_pipeline(config)
    assert Path(outputs["metrics"]).exists()
    assert Path(outputs["generations"]).exists()
    csv_text = Path(outputs["metrics"]).read_text(encoding="utf-8")
    assert "body_direct" in csv_text
