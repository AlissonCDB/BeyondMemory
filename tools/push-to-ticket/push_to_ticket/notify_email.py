"""Envio dos guias de QA por e-mail, via SMTP da própria conta (só biblioteca padrão do Python).

Ativa quando `email.enabled: true` no .push-to-ticket.yml e as variáveis SMTP_* existem:
  SMTP_HOST, SMTP_PORT (padrão 587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM (padrão = SMTP_USER)
"""
from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

MAX_ATTACH_BYTES = 15 * 1024 * 1024  # margem abaixo do limite comum de 20-25 MB


def missing_settings(cfg: dict) -> list[str]:
    e = cfg.get("email", {}) or {}
    miss = []
    if e.get("enabled") is not True:
        miss.append("email.enabled está false")
    if not e.get("to"):
        miss.append("email.to vazio")
    for var in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
        if not os.environ.get(var):
            miss.append(f"{var} ausente")
    return miss


def send(cfg: dict, summary_md: str, pdfs: list[Path], meta: dict) -> str:
    e = cfg["email"]
    to = e["to"] if isinstance(e["to"], list) else [e["to"]]
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    sender = os.environ.get("SMTP_FROM") or user

    msg = EmailMessage()
    prefix = e.get("subject_prefix", "[Push-to-Ticket]")
    msg["Subject"] = f"{prefix} {len(pdfs)} guia(s) de QA · {meta.get('branch', '')} · {meta.get('commit', '')[:7]}"
    msg["From"] = sender
    msg["To"] = ", ".join(to)

    run_url = meta.get("run_url", "")
    body = [summary_md.replace("**", "").replace("`", ""), ""]
    if run_url:
        body.append(f"Execução no GitHub: {run_url}")
    if meta.get("commit_url"):
        body.append(f"Commit: {meta['commit_url']}")

    total, skipped = 0, []
    attach = []
    for p in pdfs:
        size = p.stat().st_size
        if total + size > MAX_ATTACH_BYTES:
            skipped.append(p.name)
            continue
        total += size
        attach.append(p)
    if skipped:
        body.append("\nAnexos que passaram do limite de tamanho (baixe pela execução no GitHub): " + ", ".join(skipped))
    msg.set_content("\n".join(body))

    for p in attach:
        msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf", filename=p.name)

    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    return f"E-mail enviado para {', '.join(to)} com {len(attach)} anexo(s)."
