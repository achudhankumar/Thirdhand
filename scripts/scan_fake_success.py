"""AST-based Fake-Success Scanner for services/ and routers/.

Detects unguarded banned success phrases outside comments, docstrings,
truth-contract guard lists, and explicit negation contexts.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

BANNED_PHRASES: tuple[str, ...] = (
    "order placed",
    "ticket booked",
    "seats locked",
    "message delivered",
    "rider assigned",
    "cart ready",
    "item_added_to_live_cart",
    "auth_mock_demo",
)

NEGATION_PATTERN = re.compile(
    r"\b(never|not|cannot|can't|won't|banned|disabled|unsupported|forbidden|prohibited|reject|rejected)\b",
    re.IGNORECASE,
)

GUARD_NAME_PATTERN = re.compile(
    r"(banned|forbidden|blocked|guard|disallowed|prohibited|truth_contract)",
    re.IGNORECASE,
)

DEFAULT_SCAN_DIRS: tuple[str, ...] = ("services", "routers")


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    phrase: str
    snippet: str

    def format(self) -> str:
        return f"{self.file}:{self.line}: banned phrase '{self.phrase}' -> {self.snippet}"


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    ids.add(id(val))
    return ids


def _guard_container_node_ids(tree: ast.AST) -> set[int]:
    """Collect string constant node IDs inside truth-contract guard lists/sets/tuples."""
    ids: set[int] = set()

    def _mark_strings(sub: ast.AST) -> None:
        for child in ast.walk(sub):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                ids.add(id(child))

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            target_names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(GUARD_NAME_PATTERN.search(name) for name in target_names):
                _mark_strings(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if GUARD_NAME_PATTERN.search(node.target.id) and node.value is not None:
                _mark_strings(node.value)
    return ids


def _is_negated_context(lines: list[str], lineno: int, text: str) -> bool:
    if NEGATION_PATTERN.search(text):
        return True
    # Check current line and immediate surrounding block (e.g., guard if-block returning unsupported)
    start = max(0, lineno - 4)
    end = min(len(lines), lineno + 16)
    preceding = "\n".join(lines[start:lineno])
    following = "\n".join(lines[lineno - 1:end])
    if NEGATION_PATTERN.search(lines[lineno - 1]):
        return True
    # Guard check like `if command.startswith("auth_mock_demo_")` and its body returning unsupported/disabled
    if re.search(r'\b(startswith|in)\b', preceding) and re.search(
        r'"status"\s*:\s*"unsupported"|disabled|never|banned', following, re.IGNORECASE
    ):
        return True
    return False


def _extract_candidate_strings(node: ast.AST, doc_ids: set[int], guard_ids: set[int]) -> list[tuple[int, str]]:
    results: list[tuple[int, str]] = []
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            else:
                parts.append(" ")
        combined = "".join(parts)
        if combined.strip():
            results.append((getattr(node, "lineno", 1), combined))
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        if id(node) not in doc_ids and id(node) not in guard_ids:
            results.append((getattr(node, "lineno", 1), node.value))
    return results


def scan_file(path: Path, root: Path | None = None) -> list[Violation]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    lines = source.splitlines()
    doc_ids = _docstring_node_ids(tree)
    guard_ids = _guard_container_node_ids(tree)

    rel_path = str(path.relative_to(root)) if root else str(path)
    violations: list[Violation] = []
    seen: set[tuple[int, str]] = set()

    # Walk parent->child so JoinedStr constants aren't double-counted
    joined_child_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for v in node.values:
                if isinstance(v, ast.Constant):
                    joined_child_ids.add(id(v))

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) in joined_child_ids:
            continue
        for lineno, text in _extract_candidate_strings(node, doc_ids, guard_ids):
            lower = text.casefold()
            for phrase in BANNED_PHRASES:
                if phrase in lower:
                    if _is_negated_context(lines, lineno, text):
                        continue
                    key = (lineno, phrase)
                    if key in seen:
                        continue
                    seen.add(key)
                    snippet = lines[lineno - 1].strip() if 0 < lineno <= len(lines) else text.strip()
                    violations.append(
                        Violation(
                            file=rel_path.replace("\\", "/"),
                            line=lineno,
                            phrase=phrase,
                            snippet=snippet,
                        )
                    )
    return violations


def scan_project(root: Path | None = None, dirs: tuple[str, ...] = DEFAULT_SCAN_DIRS) -> tuple[list[Violation], int]:
    base = (root or Path(__file__).resolve().parent.parent).resolve()
    violations: list[Violation] = []
    files_scanned = 0
    for dirname in dirs:
        target_dir = base / dirname
        if not target_dir.is_dir():
            continue
        for py_file in sorted(target_dir.rglob("*.py")):
            files_scanned += 1
            violations.extend(scan_file(py_file, root=base))
    return violations, files_scanned


def main() -> int:
    violations, files_scanned = scan_project()
    if violations:
        for v in violations:
            print(v.format())
        print(f"FAILED: {len(violations)} fake-success violation(s) found across {files_scanned} files.")
        return 1
    print(f"OK: 0 fake-success violations found across {files_scanned} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
