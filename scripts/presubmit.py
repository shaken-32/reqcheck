"""Pre-submission repository check: python scripts/presubmit.py

Checks what most often fails hackathon submissions:
  * .env and keys are not in git; the root has .env.example without a key;
  * the root has main.py, README.md and requirements.txt;
  * tracked files contain nothing that looks like a Google API key;
  * the working tree is clean (otherwise the agent version in the report passport ends with -dirty);
  * tests pass.
Exit code 0 - everything is fine.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{35}")
problems: list[str] = []
notes: list[str] = []


def git(*args: str) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def main() -> int:
    example = ROOT / ".env.example"
    if not example.is_file():
        problems.append("no .env.example in the repository root")
    elif re.search(r"^GEMINI_API_KEY=\S+", example.read_text(encoding="utf-8"), re.M):
        problems.append(".env.example contains a GEMINI_API_KEY value - leave it empty")

    for required in ("main.py", "README.md", "requirements.txt"):
        if not (ROOT / required).is_file():
            problems.append(f"no {required} in the repository root")

    rc, tracked = git("ls-files")
    if rc != 0:
        notes.append("git is unavailable or this is not a repository - git checks skipped")
        files = [p for p in ROOT.rglob("*") if p.is_file() and not any(
            part in {".git", "env", "venv", ".venv", ".cache", "media", "__pycache__"} for part in p.parts)]
        tracked_list = [str(p.relative_to(ROOT)) for p in files]
    else:
        tracked_list = [t for t in tracked.splitlines() if t]
        for bad in (".env", "db.sqlite3"):
            if bad in tracked_list:
                problems.append(f"{bad} is tracked by git - remove it: git rm --cached {bad}")
        if any(t.startswith(("env/", "venv/", ".venv/")) for t in tracked_list):
            problems.append("a virtual environment is tracked by git - add env/ to .gitignore and run git rm -r --cached env")
        _, status = git("status", "--porcelain", "--untracked-files=no")
        if status.strip():
            notes.append("uncommitted changes: the agent version in the passport will end with -dirty")

    for rel in tracked_list:
        p = ROOT / rel
        if p.suffix.lower() in {".pdf", ".docx", ".png", ".jpg", ".sqlite3", ".pyc"} or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if KEY_RE.search(text):
            problems.append(f"something that looks like a Google API key in {rel}")

    t = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                       cwd=ROOT, capture_output=True, text=True)
    if t.returncode != 0:
        problems.append("tests fail:\n" + t.stderr[-1500:])

    for n in notes:
        print(f"[!] {n}")
    for p in problems:
        print(f"[X] {p}")
    if not problems:
        print("[OK] the repository is ready for submission")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
