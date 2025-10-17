#!/usr/bin/env python3

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def load_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise SystemExit(f"Required prompt file missing: {path}") from exc


def collect_reference_images(ref_dir: Path) -> List[Path]:
    if not ref_dir.exists():
        return []
    return sorted(
        [
            path
            for path in ref_dir.iterdir()
            if path.suffix.lower() in IMAGE_EXTENSIONS and path.is_file()
        ]
    )


def build_input_text(wrap_text: str, user_request: str) -> str:
    base = wrap_text.rstrip()
    if base:
        base += "\n"
    return f'{base}"{user_request}"\n'


def run_codex(system_path: Path, input_path: Path, attachments: List[Path], cwd: Path) -> str:
    cmd = ["codex", "chat", "--system", str(system_path), "--input", str(input_path)]
    for attachment in attachments:
        cmd.extend(["--attach", str(attachment)])

    try:
        completed = subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            cwd=str(cwd),
        )
    except FileNotFoundError as exc:
        raise SystemExit("codex CLI is not available in PATH") from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.strip()
        stdout = exc.stdout.strip()
        message = "Codex CLI call failed"
        if stdout:
            message += f"\nstdout:\n{stdout}"
        if stderr:
            message += f"\nstderr:\n{stderr}"
        raise SystemExit(message) from exc

    return completed.stdout.strip()


def validate_payload(raw: str) -> dict:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Codex response is not valid JSON: {exc.msg}") from exc

    operations = payload.get("operations")
    if not isinstance(operations, list):
        raise SystemExit("Codex response missing 'operations' list")
    for index, op in enumerate(operations):
        if not isinstance(op, dict):
            raise SystemExit(f"Operation at index {index} is not an object")
        if "op" not in op:
            raise SystemExit(f"Operation at index {index} missing 'op' key")
    return payload


def atomic_write_json(target_path: Path, content: dict):
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(target_path.parent), delete=False) as temp:
        json.dump(content, temp, indent=2)
        temp.flush()
        temp_path = Path(temp.name)
    temp_path.replace(target_path)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate Geometry Nodes operations via Codex CLI"
    )
    parser.add_argument("request", help="Natural language Geometry Nodes change request")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    system_path = project_root / "prompts" / "system_ops.txt"
    wrap_path = project_root / "prompts" / "wrap_user_goal.txt"
    inbox_path = project_root / "watch" / "inbox" / "ops.json"
    ref_dir = project_root / "watch" / "ref"

    _ = load_text(system_path)
    wrap_text = load_text(wrap_path)
    input_text = build_input_text(wrap_text, args.request)

    attachments = collect_reference_images(ref_dir)

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as temp_input:
        temp_input.write(input_text)
        temp_input.flush()
        temp_input_path = Path(temp_input.name)

    try:
        raw_response = run_codex(system_path, temp_input_path, attachments, project_root)
    finally:
        temp_input_path.unlink(missing_ok=True)

    payload = validate_payload(raw_response)
    atomic_write_json(inbox_path, payload)

    print(str(inbox_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
