"""Shared helpers for AGT-06 file_findings hermetic CLI tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MODULE = "ops.agentic_testing.file_findings"

SURPRISING_FP = "ERROR boom at <path>"
SURPRISING_SAMPLE = '{"level":"ERROR","message":"boom at /tmp/x"}'


def run_cli(
    bundle: Path,
    *,
    bin_dir: Path | None,
    extra: list[str] | None = None,
    path_only: str | None = None,
    state_file: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO)
    if path_only is not None:
        env["PATH"] = path_only
    elif bin_dir is not None:
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    resolved_state = state_file or (bundle.parent / "filer-state.json")
    cmd = [
        sys.executable,
        "-m",
        MODULE,
        "--bundle",
        str(bundle),
        "--state-file",
        str(resolved_state),
        *(extra or []),
    ]
    return subprocess.run(
        cmd,
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def write_provenance(bundle: Path, origin: str = "live") -> None:
    (bundle / "run.provenance").write_text(
        json.dumps({"origin": origin}, indent=2) + "\n",
        encoding="utf-8",
    )


def write_bundle(
    tmp_path: Path,
    *,
    surprising: list[dict] | None = None,
    review: str | None = None,
    steps: list[dict] | None = None,
    audio_internal: list[str] | None = None,
    run_name: str = "20260912T024616Z",
    origin: str = "live",
) -> Path:
    bundle = tmp_path / run_name
    bundle.mkdir(parents=True, exist_ok=True)
    write_provenance(bundle, origin)
    ledger = {
        "expected": [],
        "surprising": surprising or [],
        "counts": {
            "extracted": len(surprising or []),
            "expected": 0,
            "surprising": len(surprising or []),
        },
    }
    (bundle / "ledger.json").write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    if review is not None:
        (bundle / "review.md").write_text(review, encoding="utf-8")
    if steps is not None:
        lines = [json.dumps(row) for row in steps]
        (bundle / "steps.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if audio_internal is not None:
        (bundle / "audio-internal.jsonl").write_text(
            "\n".join(audio_internal) + "\n",
            encoding="utf-8",
        )
    return bundle


def write_fake_gh(
    tmp_path: Path,
    *,
    open_issues: list[dict] | None = None,
    fail_issue_create_times: int = 0,
) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh_path = bin_dir / "gh"
    open_issues_path = tmp_path / "open-issues.json"
    open_issues_path.write_text(json.dumps(open_issues or []), encoding="utf-8")
    (tmp_path / "gh-config.json").write_text(
        json.dumps({"fail_issue_create_times": fail_issue_create_times}),
        encoding="utf-8",
    )
    gh_path.write_text(
        textwrap.dedent(
            f"""\
            #!{sys.executable}
            import json
            import sys
            from pathlib import Path

            root = Path({str(tmp_path)!r})
            config = json.loads((root / "gh-config.json").read_text(encoding="utf-8"))
            log_path = root / "gh-log.jsonl"
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(sys.argv[1:]) + "\\n")

            args = sys.argv[1:]
            if not args:
                sys.stderr.write("unexpected gh argv\\n")
                raise SystemExit(2)

            if args[0] == "api" and len(args) >= 2 and "repos/" in args[1] and "issues?" in args[1]:
                from urllib.parse import parse_qs, urlparse

                query = parse_qs(urlparse("http://x/" + args[1]).query)
                page = int((query.get("page") or ["1"])[0])
                if page > 1:
                    print("[]", end="")
                else:
                    print((root / "open-issues.json").read_text(encoding="utf-8"), end="")
                raise SystemExit(0)

            if args[0:2] == ["issue", "create"]:
                counter_path = root / "issue-create-count"
                count = int(counter_path.read_text(encoding="utf-8")) if counter_path.is_file() else 0
                counter_path.write_text(str(count + 1), encoding="utf-8")
                if count < int(config.get("fail_issue_create_times") or 0):
                    sys.stderr.write("issue create failed\\n")
                    raise SystemExit(1)
                title = None
                body = None
                labels: list[str] = []
                index = 2
                while index < len(args):
                    if args[index] == "--title" and index + 1 < len(args):
                        title = args[index + 1]
                        index += 2
                        continue
                    if args[index] == "--body" and index + 1 < len(args):
                        body = args[index + 1]
                        index += 2
                        continue
                    if args[index] == "--label" and index + 1 < len(args):
                        labels.append(args[index + 1])
                        index += 2
                        continue
                    index += 1
                created_path = root / "created.jsonl"
                with created_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({{"title": title, "body": body, "labels": labels}}) + "\\n")
                count = sum(1 for _ in created_path.open(encoding="utf-8"))
                print(f"https://github.com/maintainer/music-dj-tools/issues/{{5000 + count}}")
                raise SystemExit(0)

            if args[0:2] == ["issue", "comment"]:
                number = args[2]
                body = None
                index = 3
                while index < len(args):
                    if args[index] == "--body" and index + 1 < len(args):
                        body = args[index + 1]
                        index += 2
                        continue
                    index += 1
                comments_path = root / "comments.jsonl"
                with comments_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({{"number": int(number), "body": body}}) + "\\n")
                print("ok")
                raise SystemExit(0)

            sys.stderr.write("unexpected gh argv\\n")
            raise SystemExit(2)
            """
        ),
        encoding="utf-8",
    )
    gh_path.chmod(0o755)
    return bin_dir


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _cli_json(stdout: str) -> dict:
    """Parse the JSON object printed by a file_findings CLI invocation."""
    return json.loads(stdout.strip())


def _assert_surprising_planned_row(payload: dict) -> None:
    """Assert dry-run planned output for the standard surprising fixture row."""
    assert payload["run_id"] == "20260912T024616Z"
    assert len(payload["planned"]) == 1
    planned = payload["planned"][0]
    assert planned["title"] == f"AGT finding: {SURPRISING_FP}"
    assert planned["labels"] == ["source:agentic-testing", "queue:ready", "queue:p2"]
