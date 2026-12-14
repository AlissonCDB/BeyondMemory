"""Coleta do diff do push, filtros de arquivos e máscara de segredos (RF-02, RF-03, RF-04)."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from fnmatch import fnmatch

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ZERO_SHA = "0" * 40

STATUS = {"A": "Novo", "M": "Modificado", "D": "Removido", "T": "Modificado"}


@dataclass
class ChangedFile:
    path: str
    status: str            # Novo / Modificado / Removido
    added: int
    removed: int
    diff: str = ""
    truncated: bool = False
    masked: int = 0        # quantos trechos foram mascarados


@dataclass
class PushDiff:
    base: str
    head: str
    files: list[ChangedFile] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    sensitive_skipped: list[str] = field(default_factory=list)
    partial: bool = False  # True quando o limite total cortou parte do diff

    @property
    def total_added(self) -> int:
        return sum(f.added for f in self.files)

    @property
    def total_removed(self) -> int:
        return sum(f.removed for f in self.files)


def _git(*args: str, cwd: str | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def resolve_base(before: str | None, head: str, cwd: str | None = None) -> str:
    """Commit de comparação. Em branch nova (before = 000...) usa o pai do head, ou a árvore vazia."""
    if before and before != ZERO_SHA:
        try:
            _git("cat-file", "-e", f"{before}^{{commit}}", cwd=cwd)
            return before
        except subprocess.CalledProcessError:
            pass
    try:
        return _git("rev-parse", f"{head}^", cwd=cwd).strip()
    except subprocess.CalledProcessError:
        return EMPTY_TREE


def matches(path: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if fnmatch(path, pat):
            return True
        if pat.startswith("**/") and fnmatch(path, pat[3:]):
            return True
    return False


def should_skip(base: str, head: str, marker: str, cwd: str | None = None) -> bool:
    """True se TODOS os commits do push tiverem a marcação de pular (ex.: [skip-doc])."""
    if not marker:
        return False
    rng = head if base == EMPTY_TREE else f"{base}..{head}"
    out = _git("log", "--format=%B%x00", rng, cwd=cwd)
    messages = [m.strip() for m in out.split("\x00") if m.strip()]
    return bool(messages) and all(marker.lower() in m.lower() for m in messages)


_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),  # JWT
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|secret|token|password|passwd|pwd|senha)\s*[:=]\s*['\"]?)([^'\"\s,;]{6,})"),
]


def mask_secrets(text: str) -> tuple[str, int]:
    count = 0

    def repl(m: re.Match) -> str:
        nonlocal count
        count += 1
        if m.lastindex and m.lastindex >= 1 and m.re.groups >= 1:
            return m.group(1) + "***MASCARADO***"
        return "***MASCARADO***"

    for pat in _SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text, count


def collect(before: str | None, head: str, cfg: dict, cwd: str | None = None) -> PushDiff:
    base = resolve_base(before, head, cwd)
    result = PushDiff(base=base, head=head)

    name_status = _git("diff", "--no-renames", "--name-status", base, head, cwd=cwd)
    numstat = _git("diff", "--no-renames", "--numstat", base, head, cwd=cwd)

    stats: dict[str, tuple[int, int] | None] = {}
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a, r, path = parts[0], parts[1], parts[2]
        stats[path] = None if a == "-" else (int(a), int(r))  # "-" = binário

    limits = cfg["limits"]
    budget = limits["max_chars_total"]

    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        code, path = parts[0][0], parts[-1]

        if matches(path, cfg["sensitive"]):
            result.sensitive_skipped.append(path)
            continue
        if matches(path, cfg["exclude"]) or stats.get(path) is None:
            result.ignored.append(path)
            continue

        added, removed = stats[path]
        cf = ChangedFile(path=path, status=STATUS.get(code, "Modificado"), added=added, removed=removed)

        if code != "D":
            raw = _git("diff", "--no-renames", "--unified=5", base, head, "--", path, cwd=cwd)
            raw, cf.masked = mask_secrets(raw)
            if len(raw) > limits["max_chars_per_file"]:
                raw = raw[: limits["max_chars_per_file"]] + "\n[... diff cortado pelo limite por arquivo ...]"
                cf.truncated = True
            if len(raw) > budget:
                raw = raw[: max(budget, 0)] + "\n[... diff cortado pelo limite total ...]"
                cf.truncated = True
                result.partial = True
            budget -= len(raw)
            cf.diff = raw
        result.files.append(cf)

    return result
