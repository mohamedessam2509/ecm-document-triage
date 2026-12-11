import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INVOICE = "samples/invoice_northwind_2026_0417.pdf"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "ECM_TRIAGE_MODE": "demo"}
    env.pop("XAI_API_KEY", None)
    return subprocess.run(
        [sys.executable, "-m", "ecm_triage", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


def test_demo_run_prints_valid_json_without_an_api_key():
    result = run_cli(INVOICE, "--demo")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mode"] == "demo"
    assert payload["result"]["document_class"] == "Invoice"
    assert payload["suggested_metadata"]["category"] == "ECM Document Triage"
    assert payload["source"]["format"] == "pdf"


def test_output_flag_writes_the_same_json(tmp_path):
    output = tmp_path / "result.json"
    result = run_cli(INVOICE, "--demo", "--output", str(output))
    assert result.returncode == 0, result.stderr
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["result"]["document_class"] == "Invoice"


def test_missing_file_exits_with_code_two():
    result = run_cli("samples/not-here.pdf", "--demo")
    assert result.returncode == 2
    assert "error:" in result.stderr
