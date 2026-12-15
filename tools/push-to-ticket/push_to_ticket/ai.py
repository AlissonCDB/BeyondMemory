"""Análise do diff com Claude e validação da resposta (RF-05, RF-06, RF-13)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from jsonschema import Draft202012Validator

from .diff import PushDiff

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "analise.md"

_str = {"type": "string"}
_str_list = {"type": "array", "items": _str}

SCHEMA = {
    "type": "object",
    "required": ["funcionalidades"],
    "properties": {
        "funcionalidades": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["titulo", "tipo", "resumo", "onde", "arquivos", "requisitos", "fluxo",
                             "pre_condicoes", "cenarios", "regressao", "riscos", "a_confirmar", "confianca"],
                "properties": {
                    "titulo": _str, "resumo": _str,
                    "tipo": {"enum": ["New Feature", "Improvement", "Fix", "Ajuste técnico"]}, "quem_usa": _str, "onde": _str,
                    "arquivos": {"type": "array", "items": _str, "minItems": 1},
                    "requisitos": {"type": "array", "items": {
                        "type": "object", "required": ["id", "texto", "origem"],
                        "properties": {"id": _str, "texto": _str, "origem": _str}}},
                    "fluxo": {"type": "array", "items": _str, "minItems": 2, "maxItems": 6},
                    "fluxo_destaque": {"type": ["integer", "null"]},
                    "fluxo_nota": _str,
                    "pre_condicoes": _str_list,
                    "cenarios": {"type": "array", "minItems": 1, "items": {
                        "type": "object", "required": ["id", "cenario", "passos", "resultado", "tipo"],
                        "properties": {"id": _str, "cenario": _str, "passos": _str, "resultado": _str,
                                       "tipo": {"enum": ["Positivo", "Negativo", "Borda"]}}}},
                    "regressao": _str_list, "riscos": _str_list, "a_confirmar": _str_list,
                    "confianca": {"enum": ["Alta", "Média", "Baixa"]},
                },
            },
        }
    },
}
_validator = Draft202012Validator(SCHEMA)


class AnalysisError(RuntimeError):
    pass


def build_user_message(pd: PushDiff, meta: dict) -> str:
    parts = [
        f"Repositório: {meta.get('repo', '')}",
        f"Branch: {meta.get('branch', '')}",
        f"Commit: {pd.head}",
        f"Mensagens dos commits:\n{meta.get('messages', '').strip()}",
        "",
        "Arquivos para classificar (todos devem aparecer em exatamente uma funcionalidade):",
        *[f"- {f.path} ({f.status}, +{f.added}/-{f.removed})" for f in pd.files],
        "",
    ]
    if pd.partial:
        parts.append("ATENÇÃO: o diff foi cortado por tamanho; marque a confiança como Baixa onde faltar contexto.\n")
    for f in pd.files:
        body = f.diff if f.diff else "(arquivo removido; sem conteúdo)"
        parts.append(f"===== {f.path} =====\n{body}\n")
    return "\n".join(parts)


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Resposta sem objeto JSON")
    return json.loads(text[start:end + 1])


def validate(data: dict, expected_files: list[str]) -> list[str]:
    errors = [f"{'/'.join(map(str, e.path)) or 'raiz'}: {e.message}" for e in _validator.iter_errors(data)]
    if errors:
        return errors
    seen: dict[str, int] = {}
    for func in data["funcionalidades"]:
        for p in func["arquivos"]:
            seen[p] = seen.get(p, 0) + 1
    missing = [p for p in expected_files if p not in seen]
    dup = [p for p, n in seen.items() if n > 1]
    extra = [p for p in seen if p not in expected_files]
    if missing:
        errors.append(f"Arquivos sem funcionalidade: {', '.join(missing)}")
    if dup:
        errors.append(f"Arquivos em mais de uma funcionalidade: {', '.join(dup)}")
    if extra:
        errors.append(f"Arquivos que não estão no push: {', '.join(extra)}")
    return errors


USAGE_KEYS = ("tokens_entrada", "tokens_cache_criacao", "tokens_cache_leitura", "tokens_saida")


def _new_usage(provider: str) -> dict:
    return {"provedor": provider, "modelo": "", "chamadas": 0, **{k: 0 for k in USAGE_KEYS},
            "tokens_total": 0, "custo_usd": None, "duracao_ia_s": 0.0}


def _add_usage(total: dict, part: dict) -> None:
    total["chamadas"] += 1
    for k in USAGE_KEYS:
        total[k] += int(part.get(k) or 0)
    total["tokens_total"] = sum(total[k] for k in USAGE_KEYS)
    if part.get("custo_usd") is not None:
        total["custo_usd"] = round((total["custo_usd"] or 0) + float(part["custo_usd"]), 6)
    total["duracao_ia_s"] = round(total["duracao_ia_s"] + float(part.get("duracao_ia_s") or 0), 1)
    if part.get("modelo"):
        total["modelo"] = part["modelo"]


def _api_cost(u: dict, cfg: dict) -> float | None:
    """Custo pela tabela de preços do .push-to-ticket.yml (USD por milhão de tokens). Sem tabela, None."""
    p = cfg["ai"].get("precos_usd_por_milhao") or {}
    if not p.get("entrada") or not p.get("saida"):
        return None
    return round((u["tokens_entrada"] * p["entrada"] + u["tokens_saida"] * p["saida"]
                  + u["tokens_cache_criacao"] * p.get("cache_escrita", p["entrada"])
                  + u["tokens_cache_leitura"] * p.get("cache_leitura", p["entrada"])) / 1_000_000, 6)


class _CallError(RuntimeError):
    """Falha transitória ao chamar a IA (rede, limite, processo)."""


def _call_api(system: str, messages: list[dict], cfg: dict) -> tuple[str, dict]:
    import anthropic  # importado só no modo API

    client = anthropic.Anthropic()  # lê ANTHROPIC_API_KEY do ambiente
    t0 = time.time()
    try:
        resp = client.messages.create(model=cfg["ai"]["model"], max_tokens=int(cfg["ai"]["max_tokens"]),
                                      system=system, messages=messages)
    except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as e:
        raise _CallError(f"Falha de chamada à API: {e}") from e
    u = getattr(resp, "usage", None)
    usage = {"tokens_entrada": getattr(u, "input_tokens", 0) or 0,
             "tokens_saida": getattr(u, "output_tokens", 0) or 0,
             "tokens_cache_criacao": getattr(u, "cache_creation_input_tokens", 0) or 0,
             "tokens_cache_leitura": getattr(u, "cache_read_input_tokens", 0) or 0,
             "duracao_ia_s": time.time() - t0, "modelo": getattr(resp, "model", cfg["ai"]["model"])}
    usage["custo_usd"] = _api_cost(usage, cfg)
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text"), usage


def _call_claude_code(system: str, messages: list[dict], cfg: dict) -> tuple[str, dict]:
    """Usa o Claude Code instalado no computador (login da assinatura), sem chave de API."""
    exe = shutil.which(cfg["ai"].get("claude_code_bin") or "claude")
    if not exe:
        raise AnalysisError("Claude Code não encontrado. Instale e faça login (comando `claude`) "
                            "ou defina ai.claude_code_bin no .push-to-ticket.yml.")

    # Tudo vai pelo stdin (instruções + conversa): evita limites e quebras de linha em argumentos no Windows
    parts = [f"### INSTRUÇÕES\n{system}"]
    for m in messages:
        tag = "PEDIDO" if m["role"] == "user" else "SUA RESPOSTA ANTERIOR"
        parts.append(f"### {tag}\n{m['content']}")
    prompt = "\n\n".join(parts)

    env = dict(os.environ)
    # Garante que o Claude Code use o login da assinatura, e não uma chave de API cobrada à parte
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)

    cmd = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    if cfg["ai"].get("claude_code_model"):
        cmd += ["--model", str(cfg["ai"]["claude_code_model"])]
    cmd += list(cfg["ai"].get("claude_code_extra_args") or [])
    with tempfile.TemporaryDirectory(prefix="ptt-") as tmp:  # pasta vazia: a IA não enxerga o repositório
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", cwd=tmp, env=env,
                                  timeout=int(cfg["ai"].get("timeout_s", 600)))
        except subprocess.TimeoutExpired as e:
            raise _CallError("Claude Code não respondeu dentro do tempo limite") from e

    out = (proc.stdout or "").strip()
    if proc.returncode != 0 and not out:
        raise _CallError(f"Claude Code saiu com código {proc.returncode}: {(proc.stderr or '').strip()[:500]}")
    try:
        envelope = json.loads(out)
    except json.JSONDecodeError:
        return out, {}  # versão que devolve texto puro: sem números de consumo
    if not isinstance(envelope, dict):
        return out, {}
    if envelope.get("is_error"):
        msg = str(envelope.get("result") or "")
        if envelope.get("api_error") == "no_credential" or "login" in msg.lower():
            raise AnalysisError("Claude Code não está logado. Abra um terminal, rode `claude` e faça login "
                                "com a sua conta (a mesma do Claude Desktop).")
        raise _CallError(f"Claude Code devolveu erro: {msg[:500]}")
    u = envelope.get("usage") or {}
    models = envelope.get("modelUsage") or {}
    usage = {"tokens_entrada": u.get("input_tokens", 0), "tokens_saida": u.get("output_tokens", 0),
             "tokens_cache_criacao": u.get("cache_creation_input_tokens", 0),
             "tokens_cache_leitura": u.get("cache_read_input_tokens", 0),
             # custo que o próprio Claude Code calcula: quanto seria pela API (com a assinatura, não é cobrado)
             "custo_usd": envelope.get("total_cost_usd"),
             "duracao_ia_s": (envelope.get("duration_ms") or 0) / 1000,
             "modelo": ", ".join(models.keys()) if isinstance(models, dict) else ""}
    if "result" in envelope:
        return str(envelope["result"]), usage
    return out, usage


def analyze(pd: PushDiff, meta: dict, cfg: dict) -> tuple[dict, dict]:
    """Devolve (análise validada, consumo somado de todas as chamadas à IA)."""
    expected = [f.path for f in pd.files]

    # Modo offline/teste: usa uma resposta pronta em vez de chamar a IA
    fake = os.environ.get("PTT_AI_RESPONSE_FILE")
    if fake:
        data = _extract_json(Path(fake).read_text(encoding="utf-8"))
        errs = validate(data, expected)
        if errs:
            raise AnalysisError("Resposta simulada inválida:\n- " + "\n- ".join(errs))
        return data, _new_usage("simulado")

    provider = cfg["ai"].get("provider", "claude-code")
    usage = _new_usage(provider)
    call = _call_claude_code if provider == "claude-code" else _call_api
    system = PROMPT_PATH.read_text(encoding="utf-8")
    messages = [{"role": "user", "content": build_user_message(pd, meta)}]
    retries = int(cfg["ai"]["retries"])
    last_err = ""

    for attempt in range(1, retries + 1):
        try:
            text, part = call(system, messages, cfg)
            _add_usage(usage, part)
        except _CallError as e:
            last_err = str(e)
            time.sleep(2 ** attempt)
            continue

        try:
            data = _extract_json(text)
            errs = validate(data, expected)
        except (ValueError, json.JSONDecodeError) as e:
            errs = [f"JSON inválido: {e}"]
        if not errs:
            return data, usage
        last_err = "\n- ".join(errs)
        # devolve os erros para a IA corrigir na próxima tentativa
        messages = messages[:1] + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": "A resposta não passou na validação:\n- " + last_err +
             "\nCorrija e responda somente com o JSON completo."},
        ]

    err = AnalysisError(f"Análise falhou após {retries} tentativas. Último erro:\n- {last_err}")
    err.usage = usage  # tokens gastos mesmo sem resultado
    raise err
