"""Orquestra o pipeline: diff -> IA -> PDF de QA -> Monday (travado por padrão)."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import ai, diff, monday, notify_email, qa_pdf
from .config import load_config


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()[:60] or "funcionalidade"


def git_out(*args: str, cwd: str | None = None) -> str:
    try:
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    except subprocess.CalledProcessError:
        return ""


def github_url_from_remote(cwd: str | None = None) -> str:
    """https://github.com/dono/repo a partir do remote origin (https ou ssh). Vazio se não for GitHub."""
    url = git_out("remote", "get-url", "origin", cwd=cwd)
    m = re.match(r"^(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return f"https://github.com/{m.group(1)}" if m else ""


CSV_COLS = ["data_hora", "commit", "branch", "provedor", "modelo", "arquivos", "funcionalidades", "chamadas_ia",
            "tokens_entrada", "tokens_cache_criacao", "tokens_cache_leitura", "tokens_saida", "tokens_total",
            "custo_usd_equivalente_api", "duracao_ia_s", "duracao_total_s", "resultado"]


def append_costs(out: Path, row: dict) -> None:
    """Acumula uma linha por push em custos.csv (separador ';' e vírgula decimal, para abrir direto no Excel)."""
    path = out / "custos.csv"
    def fmt(v):
        if v is None:
            return ""
        return str(v).replace(".", ",") if isinstance(v, float) else str(v)
    new = not path.exists()
    with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
        if new:
            fh.write(";".join(CSV_COLS) + "\n")
        fh.write(";".join(fmt(row.get(c)) for c in CSV_COLS) + "\n")


def usage_text(u: dict) -> str:
    n = lambda x: f"{int(x):,}".replace(",", ".")
    cost = f"US$ {u['custo_usd']:.4f}".replace(".", ",") if u.get("custo_usd") is not None else "custo não informado"
    return (f"Consumo da IA: {n(u['tokens_total'])} tokens (entrada {n(u['tokens_entrada'])}, saída {n(u['tokens_saida'])}, "
            f"cache {n(u['tokens_cache_criacao'] + u['tokens_cache_leitura'])}) · {cost} equivalente na API · "
            f"{u['chamadas']} chamada(s) · {str(u['duracao_ia_s']).replace('.', ',')} s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Push-to-Ticket: gera guias de QA a partir de um push.")
    ap.add_argument("--before", default=os.environ.get("PTT_BEFORE", ""), help="SHA anterior ao push")
    ap.add_argument("--after", default=os.environ.get("PTT_AFTER", "HEAD"), help="SHA do último commit do push")
    ap.add_argument("--branch", default=os.environ.get("PTT_BRANCH", ""))
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--config", default=".push-to-ticket.yml")
    ap.add_argument("--repo-dir", default=None, help="Pasta do repositório (padrão: atual)")
    args = ap.parse_args(argv)

    t0 = time.time()
    cfg = load_config(args.config)
    cwd = args.repo_dir
    out = Path(cfg["output_dir"]); out.mkdir(parents=True, exist_ok=True)
    head = git_out("rev-parse", args.after, cwd=cwd) or args.after
    branch = args.branch or git_out("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
    log: dict = {"commit": head, "branch": branch, "inicio": datetime.now(timezone.utc).isoformat(),
                 "monday": "travado", "itens": [], "erros": []}

    def finish(code: int, summary: str) -> int:
        log["duracao_s"] = round(time.time() - t0, 1)
        for d in {out, Path(log.get("pasta", out))}:
            (d / "execucao.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
            (d / "resumo.md").write_text(summary, encoding="utf-8")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(summary + "\n")
        print(summary)
        return code

    # RF-01: só branches configuradas
    if cfg["branches"] and branch not in cfg["branches"]:
        log["motivo"] = f"branch {branch} não monitorada"
        return finish(0, f"Push em `{branch}` ignorado: branch não monitorada.")

    base = diff.resolve_base(args.before, head, cwd)
    if diff.should_skip(base, head, cfg["skip_marker"], cwd):
        log["motivo"] = "marcação de pular encontrada"
        return finish(0, f"Push ignorado: commit com `{cfg['skip_marker']}`.")

    # RF-02/03/04
    pd = diff.collect(args.before, head, cfg, cwd)
    log.update({"arquivos_relevantes": len(pd.files), "ignorados": pd.ignored,
                "sensiveis_excluidos": pd.sensitive_skipped, "diff_parcial": pd.partial,
                "trechos_mascarados": sum(f.masked for f in pd.files)})
    if not pd.files:
        log["motivo"] = "sem arquivos relevantes"
        return finish(0, "Nenhum arquivo relevante no push; nada a documentar.")

    rng = head if base == diff.EMPTY_TREE else f"{base}..{head}"
    meta = {
        "repo": args.repo, "branch": branch, "commit": head,
        "author": git_out("log", "-1", "--format=%an", head, cwd=cwd),
        "messages": git_out("log", "--format=- %s", rng, cwd=cwd),
        "generated_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "commit_url": "",
        "partial": pd.partial,
    }

    repo_url = f"https://github.com/{args.repo}" if args.repo else github_url_from_remote(cwd)
    if repo_url:
        meta["commit_url"] = f"{repo_url}/commit/{head}"

    def record_costs(u: dict, n_funcs: int, result: str) -> None:
        log["consumo_ia"] = u
        if u.get("provedor") == "simulado":
            return
        append_costs(out, {"data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "commit": head[:12],
                           "branch": branch, "provedor": u["provedor"], "modelo": u.get("modelo", ""),
                           "arquivos": len(pd.files), "funcionalidades": n_funcs, "chamadas_ia": u["chamadas"],
                           **{k: u[k] for k in ai.USAGE_KEYS}, "tokens_total": u["tokens_total"],
                           "custo_usd_equivalente_api": u.get("custo_usd"), "duracao_ia_s": u["duracao_ia_s"],
                           "duracao_total_s": round(time.time() - t0, 1), "resultado": result})

    # RF-05/06/07
    try:
        analysis, usage = ai.analyze(pd, meta, cfg)
    except ai.AnalysisError as e:
        log["erros"].append(str(e))
        if getattr(e, "usage", None):
            record_costs(e.usage, 0, "falha")
        return finish(1, f"Falha na análise da IA:\n\n```\n{e}\n```")
    record_costs(usage, len(analysis["funcionalidades"]), "ok")
    # Cada push ganha sua própria pasta, para não sobrescrever execuções anteriores
    run_dir = out / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{head[:7]}"
    run_dir.mkdir(parents=True, exist_ok=True)
    log["pasta"] = str(run_dir)
    (run_dir / "analise.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")

    unlocked = monday.is_unlocked(cfg)
    client = monday.MondayClient(cfg) if unlocked else None
    log["monday"] = "liberado" if unlocked else "travado: " + "; ".join(monday.lock_reasons(cfg))

    by_path = {f.path: f for f in pd.files}
    payloads = []
    # Uma chamada analisa o push inteiro: o consumo é rateado entre as funcionalidades pelo tamanho do diff
    weights = [sum(len(by_path[p].diff) + 1 for p in f["arquivos"] if p in by_path) for f in analysis["funcionalidades"]]
    wsum = sum(weights) or 1
    lines = [f"## Push-to-Ticket · commit `{head[:7]}` em `{branch}`", "", f"Pasta: `{run_dir}`", ""]
    for i, func in enumerate(analysis["funcionalidades"], 1):
        finfo = [{"path": p, "status": by_path[p].status, "added": by_path[p].added, "removed": by_path[p].removed}
                 for p in func["arquivos"] if p in by_path]
        pdf_path = str(run_dir / f"{i:02d}-{slug(func['titulo'])}.pdf")
        qa_pdf.render(func, finfo, meta, pdf_path)
        share = weights[i - 1] / wsum
        func_usage = {"tokens_total": round(usage["tokens_total"] * share),
                      "custo_usd": round(usage["custo_usd"] * share, 6) if usage.get("custo_usd") is not None else None}
        payload = monday.build_item_payload(func, meta, cfg, func["arquivos"], func_usage)
        payload["anexo"] = Path(pdf_path).name
        item = {"titulo": func["titulo"], "tipo": func.get("tipo"), "pdf": Path(pdf_path).name,
                "confianca": func["confianca"], "consumo_rateado": func_usage}
        if client:
            try:
                item["monday_item_id"], created = client.create(payload, pdf_path)
                if not created:
                    item["monday"] = "já existia para este commit; não duplicado"
            except Exception as e:  # RF-13: registra e segue com as demais
                item["erro"] = str(e); log["erros"].append(f"{func['titulo']}: {e}")
        payloads.append(payload)
        log["itens"].append(item)
        lines.append(f"- **{func['titulo']}** ({func.get('tipo', '-')}) · {len(func['cenarios'])} cenários · "
                     f"{len(func['a_confirmar'])} a confirmar · confiança {func['confianca']} · `{item['pdf']}`")

    (run_dir / "monday_payload.json").write_text(json.dumps(
        {"modo": "envio real" if unlocked else "TESTE: nada foi enviado ao Monday",
         "motivos_trava": monday.lock_reasons(cfg), "consumo_ia": usage, "itens": payloads}, ensure_ascii=False, indent=2), encoding="utf-8")

    n_ok = sum(1 for it in log["itens"] if "monday_item_id" in it)
    lines += ["", usage_text(usage), "", (f"Monday: {n_ok} de {len(log['itens'])} itens no quadro." if unlocked else
                   "**Monday travado:** nenhum ticket criado. O que seria enviado está em `monday_payload.json`.")]
    if pd.sensitive_skipped:
        lines.append(f"Arquivos sensíveis excluídos da análise: {len(pd.sensitive_skipped)}.")
    if pd.partial:
        lines.append("Atenção: diff cortado por tamanho; análise pode estar incompleta.")

    # E-mail com os PDFs (opcional; não depende do Monday)
    email_missing = notify_email.missing_settings(cfg)
    if not email_missing:
        if os.environ.get("GITHUB_RUN_ID") and args.repo:
            meta["run_url"] = f"https://github.com/{args.repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        try:
            pdfs = sorted(run_dir.glob("[0-9][0-9]-*.pdf"))
            log["email"] = notify_email.send(cfg, "\n".join(lines), pdfs, meta)
            lines.append(log["email"])
        except Exception as e:  # falha no e-mail não apaga o trabalho feito
            log["erros"].append(f"E-mail: {e}")
            lines.append(f"Falha ao enviar e-mail: {e}")
    else:
        log["email"] = "não enviado: " + "; ".join(email_missing)
    return finish(1 if log["erros"] else 0, "\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
