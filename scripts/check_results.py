"""
scripts/check_results.py — Consistency guard preventing smoke-test artifacts
under results/ from being cited in README.md as verified experimental results.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent


def find_smoke_test_violations(
    results_readme_path: Path | None = None,
    root_readme_path: Path | None = None,
) -> List[Tuple[str, str]]:
    """Return list of (filename, reason) where a smoke-test result file is cited in README.md."""
    res_readme = results_readme_path or (_REPO_ROOT / "results" / "README.md")
    main_readme = root_readme_path or (_REPO_ROOT / "README.md")

    if not res_readme.exists() or not main_readme.exists():
        return []

    smoke_files: List[str] = []
    for line in res_readme.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        fname, source_type = cells[0], cells[4].lower()
        if fname.lower() in ("result file", "---", "") or set(fname) <= {"-"}:
            continue
        if "smoke" in source_type:
            smoke_files.append(fname)

    readme_text = main_readme.read_text(encoding="utf-8")
    violations: List[Tuple[str, str]] = []
    for fname in smoke_files:
        # Allowed if README mentions it ONLY inside a smoke-test caveat, not as a real result.
        # Flag any reference to a smoke-test file unless accompanied by 'smoke test' on the same line.
        for lineno, rline in enumerate(readme_text.splitlines(), start=1):
            if re.search(rf"\b{re.escape(fname)}\b", rline):
                context_only = rline.replace(fname, "").lower()
                if "smoke test" not in context_only and "smoke" not in context_only and "not" not in context_only:
                    violations.append((fname, f"README.md line {lineno} cites smoke-test artifact '{fname}' without smoke-test label."))
    return violations


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify README.md never cites smoke-test results as real metrics.")
    parser.add_argument("--results-readme", type=Path, default=_REPO_ROOT / "results" / "README.md")
    parser.add_argument("--readme", type=Path, default=_REPO_ROOT / "README.md")
    args = parser.parse_args(argv)

    violations = find_smoke_test_violations(args.results_readme, args.readme)
    if violations:
        for fname, reason in violations:
            print(f"ERROR [{fname}]: {reason}", file=sys.stderr)
        return 1
    print("OK: No unlabelled smoke-test result references found in README.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
