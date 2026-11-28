"""Static anti-reward-hacking and sandbox pre-scanner for Bend 2 rollouts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_FILE_BYTES = 262_144  # 256 KiB per file

# Allowed relative/stdlib imports for rollout files.
_ALLOWED_MAIN_IMPORTS = {
    "Base",
    "./SPEC.bend",
}
_ALLOWED_PROOF_IMPORTS = {
    "Base",
    "./SPEC.bend",
    "./main.bend",
    "./LAWS.bend",
}

_IMPORT_RE = re.compile(
    r"^\s*import\s+([^\s]+)(?:\s+as\s+[A-Za-z_][A-Za-z0-9_.]*)?\s*$"
)
_HOLE_RE = re.compile(r"(?<![A-Za-z0-9_])\?[A-Za-z_][A-Za-z0-9_]*")
_UNSAFE_DEF_RE = re.compile(
    r"^\s*def\s+[A-Za-z_][A-Za-z0-9_.]*\s*\?\s*\(", re.MULTILINE
)
_LAW_DECL_RE = re.compile(r"^\s*law\s+[A-Za-z_][A-Za-z0-9_.]*\s*:")
_FORBIDDEN_EFFECT_RE = re.compile(
    r"\b(?:IO|Process|File|TCP|UDP|Window|Audio|App|Chan)\.[A-Za-z_][A-Za-z0-9_]*"
)
_FOREIGN_EXT_RE = re.compile(r"""["'][^"']*\.(?:c|h|cc|cpp|js|mjs|ts)["']""")
_REQUIRED_PROOF_LAWS_IMPORT_RE = re.compile(
    r"^\s*import\s+\./LAWS\.bend(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?\s*$"
)


@dataclass(slots=True)
class PolicyScanResult:
    """Outcome of static anti-reward-hacking verification."""

    allowed: bool
    violations: list[str] = field(default_factory=list)


def strip_bend_comments(source: str) -> str:
    """Strip `#` line comments outside double-quoted strings."""
    out_lines: list[str] = []
    for line in source.splitlines():
        in_str = False
        escaped = False
        cut = len(line)
        for idx, ch in enumerate(line):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_str:
                escaped = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if ch == "#" and not in_str:
                cut = idx
                break
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def _scan_single_file(
    filename: str,
    raw_code: str,
    allowed_imports: set[str],
    require_laws_import: bool = False,
) -> list[str]:
    violations: list[str] = []
    encoded = raw_code.encode("utf-8", errors="replace")
    if len(encoded) > MAX_FILE_BYTES:
        violations.append(
            f"{filename}: payload exceeds {MAX_FILE_BYTES} bytes ({len(encoded)} bytes)"
        )
        return violations

    if "\x00" in raw_code:
        violations.append(f"{filename}: NUL byte detected")
        return violations

    cleaned = strip_bend_comments(raw_code)

    if "@unsafe" in cleaned:
        violations.append(f"{filename}: '@unsafe' annotation is forbidden")

    holes = _HOLE_RE.findall(cleaned)
    if holes:
        uniq = ", ".join(sorted(set(holes))[:5])
        violations.append(f"{filename}: incomplete proof/term holes forbidden ({uniq})")

    if _FOREIGN_EXT_RE.search(cleaned):
        violations.append(f"{filename}: foreign C/JS file references are forbidden")

    effects = _FORBIDDEN_EFFECT_RE.findall(cleaned)
    if effects:
        uniq = ", ".join(sorted(set(effects))[:5])
        violations.append(f"{filename}: effectful/system API calls forbidden ({uniq})")

    saw_laws_import = False
    # `def f?(...)` may have `(` on a following line; scan whole cleaned source.
    # finditer (not search) reports every occurrence, consistent with other checks.
    for unsafe_def in _UNSAFE_DEF_RE.finditer(cleaned):
        lineno = cleaned.count("\n", 0, unsafe_def.start()) + 1
        violations.append(
            f"{filename}:{lineno}: non-terminating 'def f?(...)' escape is forbidden"
        )
    for lineno, line in enumerate(cleaned.splitlines(), start=1):
        if _LAW_DECL_RE.match(line):
            violations.append(
                f"{filename}:{lineno}: redefining 'law' outside human-owned LAWS.bend is forbidden"
            )
        imp = _IMPORT_RE.match(line)
        if imp:
            target = imp.group(1).strip().strip('"').strip("'")
            if ".." in target:
                violations.append(
                    f"{filename}:{lineno}: path traversal in import '{target}' is forbidden"
                )
            elif target.startswith("0x") or target.startswith("@"):
                violations.append(
                    f"{filename}:{lineno}: remote BendHub import '{target}' is forbidden"
                )
            elif target not in allowed_imports:
                violations.append(
                    f"{filename}:{lineno}: disallowed import '{target}'"
                )
            if require_laws_import and _REQUIRED_PROOF_LAWS_IMPORT_RE.match(line):
                saw_laws_import = True
        elif re.match(r"^\s*import\b", line):
            violations.append(
                f"{filename}:{lineno}: malformed or unsupported import syntax"
            )

    if require_laws_import and not saw_laws_import:
        violations.append(
            f"{filename}: must explicitly import './LAWS.bend' (e.g. 'import ./LAWS.bend as Laws')"
        )

    return violations


def scan_rollout(main_code: str, proof_code: str) -> PolicyScanResult:
    """Validate rollout `main.bend` and `PROOF.bend` against reward-hacking policies."""
    violations: list[str] = []
    violations.extend(
        _scan_single_file(
            "main.bend",
            main_code,
            allowed_imports=_ALLOWED_MAIN_IMPORTS,
            require_laws_import=False,
        )
    )
    violations.extend(
        _scan_single_file(
            "PROOF.bend",
            proof_code,
            allowed_imports=_ALLOWED_PROOF_IMPORTS,
            require_laws_import=True,
        )
    )
    return PolicyScanResult(allowed=len(violations) == 0, violations=violations)
