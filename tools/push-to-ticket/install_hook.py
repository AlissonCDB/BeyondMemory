"""Instala o gancho do git que gera os guias de QA a cada push (modo local, com Claude Code).

Uso, na raiz do repositório:
    py -3 tools/push-to-ticket/install_hook.py            (Windows)
    python3 tools/push-to-ticket/install_hook.py          (macOS / Linux)
    ... install_hook.py --remove                          (desinstala)
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

MARK = "# push-to-ticket (gerado por install_hook.py)"

HOOK = """#!/bin/sh
{mark}
# Roda em segundo plano e nunca bloqueia o push.
ROOT="$(git rev-parse --show-toplevel)"
PY="{python}"
OUT="$ROOT/push-to-ticket-output"
mkdir -p "$OUT"
while read local_ref local_sha remote_ref remote_sha; do
  case "$local_sha" in 0000000000000000000000000000000000000000) continue ;; esac
  case "$remote_ref" in refs/heads/*) branch="${{remote_ref#refs/heads/}}" ;; *) continue ;; esac
  (
    cd "$ROOT" && PYTHONPATH="$ROOT/tools/push-to-ticket" PYTHONIOENCODING=utf-8 PYTHONUTF8=1 \\
    nohup "$PY" -m push_to_ticket.main --before "$remote_sha" --after "$local_sha" \\
      --branch "$branch" --config "$ROOT/.push-to-ticket.yml" \\
      </dev/null >"$OUT/ultima-execucao.log" 2>&1 &
  )
  echo "push-to-ticket: gerando guias de QA de '$branch' em segundo plano (log em push-to-ticket-output/ultima-execucao.log)"
done
exit 0
"""


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true", help="remove o gancho")
    ap.add_argument("--force", action="store_true", help="substitui um pre-push existente (faz backup)")
    args = ap.parse_args()

    try:
        root = Path(git("rev-parse", "--show-toplevel"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("Rode este comando dentro do repositório git (e com o git instalado).")
        return 1
    hooks = Path(git("rev-parse", "--git-path", "hooks"))
    if not hooks.is_absolute():
        hooks = root / hooks
    hook = hooks / "pre-push"

    if args.remove:
        if hook.exists() and MARK in hook.read_text(encoding="utf-8", errors="ignore"):
            hook.unlink()
            print(f"Gancho removido: {hook}")
        else:
            print("Nenhum gancho do push-to-ticket instalado.")
        return 0

    problems = []
    if not (root / ".push-to-ticket.yml").exists():
        problems.append("Falta o arquivo .push-to-ticket.yml na raiz do repositório.")
    if not (root / "tools" / "push-to-ticket" / "push_to_ticket").exists():
        problems.append("Falta a pasta tools/push-to-ticket/ na raiz do repositório.")
    if problems:
        print("\n".join(problems))
        return 1

    if hook.exists() and MARK not in hook.read_text(encoding="utf-8", errors="ignore"):
        if not args.force:
            print(f"Já existe um gancho pre-push em {hook}. Rode de novo com --force para substituí-lo (será feito backup).")
            return 1
        backup = hook.with_name(f"pre-push.bak-{datetime.now():%Y%m%d%H%M%S}")
        hook.rename(backup)
        print(f"Backup do gancho anterior: {backup}")

    hooks.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable).as_posix()
    hook.write_text(HOOK.format(mark=MARK, python=python), encoding="utf-8", newline="\n")
    try:
        hook.chmod(0o755)
    except OSError:
        pass
    print(f"Gancho instalado: {hook}")
    print(f"Python usado: {python}")

    gi = root / ".gitignore"
    line = "push-to-ticket-output/"
    current = gi.read_text(encoding="utf-8") if gi.exists() else ""
    if line not in current.splitlines():
        with gi.open("a", encoding="utf-8") as fh:
            fh.write(("" if current.endswith("\n") or not current else "\n") + line + "\n")
        print("Adicionado ao .gitignore: push-to-ticket-output/")

    # Verificações
    ok = True
    missing = []
    for mod in ("yaml", "jsonschema", "reportlab"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        ok = False
        print(f"\n[!] Faltam bibliotecas Python: {', '.join(missing)}")
        print(f'    Instale com: "{sys.executable}" -m pip install -r tools/push-to-ticket/requirements-local.txt')
    claude = shutil.which("claude")
    if not claude:
        ok = False
        print("\n[!] Claude Code não encontrado no PATH. Instale e rode `claude` uma vez para fazer login.")
    else:
        print(f"Claude Code encontrado: {claude}")

    print("\nPronto." if ok else "\nGancho instalado, mas resolva os itens [!] acima antes do teste.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
