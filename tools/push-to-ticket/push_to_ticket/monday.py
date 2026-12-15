"""Integração com o Monday: cria um item por funcionalidade no quadro configurado.

TRAVA DE SEGURANÇA: nada é enviado ao Monday a menos que TODAS as condições abaixo sejam verdadeiras:
  1. `monday.enabled: true` no .push-to-ticket.yml
  2. variável de ambiente MONDAY_ENABLED=true
  3. `monday.board_id` preenchido
  4. variável de ambiente MONDAY_API_TOKEN presente
Em qualquer outro caso o pipeline roda em modo teste: grava em disco o que seria enviado e não abre conexão.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://api.monday.com/v2"
FILE_URL = "https://api.monday.com/v2/file"


class MondayLocked(RuntimeError):
    pass


def lock_reasons(cfg: dict) -> list[str]:
    m = cfg.get("monday", {})
    reasons = []
    if m.get("enabled") is not True:
        reasons.append("monday.enabled está false no .push-to-ticket.yml")
    if os.environ.get("MONDAY_ENABLED", "").lower() != "true":
        reasons.append("variável MONDAY_ENABLED não está como true")
    if not str(m.get("board_id") or "").strip():
        reasons.append("monday.board_id não definido")
    if not os.environ.get("MONDAY_API_TOKEN"):
        reasons.append("MONDAY_API_TOKEN ausente")
    return reasons


def is_unlocked(cfg: dict) -> bool:
    return not lock_reasons(cfg)


def _num(v) -> str | None:
    if v is None:
        return None
    return f"{v:.6f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def build_item_payload(func: dict, meta: dict, cfg: dict, files: list[str], usage: dict | None = None) -> dict:
    """Monta o que é enviado ao Monday para uma funcionalidade (usado também no modo teste).

    Cada valor segue o formato do tipo de coluna do Monday: status = {"label"}, texto = string,
    texto longo = {"text"}, link = {"url","text"}, data = {"date","time"}, números = string.
    """
    m = cfg.get("monday", {}); cols = m.get("columns", {}) or {}
    vals: dict = {}

    def put(key: str, value) -> None:
        if cols.get(key) and value not in (None, "", {}):
            vals[cols[key]] = value

    put("status", {"label": m.get("status_inicial", "Aguardando homologação")})
    put("tipo", {"label": func.get("tipo")} if func.get("tipo") else None)
    put("confianca", {"label": func.get("confianca")} if func.get("confianca") else None)
    put("commit_sha", meta["commit"])
    put("autor", meta.get("author", ""))
    put("branch", meta.get("branch", ""))
    put("arquivos", {"text": "\n".join(files)})
    if meta.get("commit_url"):
        put("link_commit", {"url": meta["commit_url"], "text": meta["commit"][:7]})
    now = datetime.now(timezone.utc)
    put("data_push", {"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S")})
    if usage:
        put("tokens", _num(usage.get("tokens_total")))
        put("custo_usd", _num(usage.get("custo_usd")))

    update = "<br>".join([
        f"<b>{func['titulo']}</b>",
        func["resumo"],
        f"Tipo: {func.get('tipo', '-')} · Confiança da IA: {func['confianca']}",
        f"Cenários de teste: {len(func['cenarios'])} · Pontos a confirmar: {len(func['a_confirmar'])}",
        "Guia de QA completo na coluna Guia de QA (PDF).",
    ])
    return {
        "board_id": str(m.get("board_id") or "<A DEFINIR>"),
        "group_id": str(m.get("group_id") or ""),
        "item_name": func["titulo"][:255],
        "column_values": vals,
        "update_body": update,
        "file_column": cols.get("guia_pdf") or "",
        "dedupe_key": {"column": cols.get("commit_sha") or "", "value": meta["commit"]},
    }


class MondayClient:
    """Cliente real. Só pode ser criado com a trava liberada."""

    def __init__(self, cfg: dict):
        reasons = lock_reasons(cfg)
        if reasons:
            raise MondayLocked("Envio ao Monday bloqueado: " + "; ".join(reasons))
        import requests  # importado só quando liberado
        self._requests = requests
        self.cfg = cfg
        self.headers = {"Authorization": os.environ["MONDAY_API_TOKEN"], "Content-Type": "application/json"}

    def _gql(self, query: str, variables: dict) -> dict:
        r = self._requests.post(API_URL, json={"query": query, "variables": variables}, headers=self.headers, timeout=30)
        r.raise_for_status()
        body = r.json()
        if body.get("errors") or body.get("error_message"):
            raise RuntimeError(f"Erro do Monday: {body.get('errors') or body.get('error_message')}")
        return body["data"]

    def find_existing(self, board_id: str, column_id: str, sha: str, title: str) -> str | None:
        """RF-09: procura item do mesmo commit e com o mesmo título."""
        if not column_id:
            return None
        q = """query ($board: ID!, $col: String!, $val: String!) {
          items_page_by_column_values(board_id: $board, limit: 50, columns: [{column_id: $col, column_values: [$val]}]) {
            items { id name } } }"""
        page = self._gql(q, {"board": board_id, "col": column_id, "val": sha})["items_page_by_column_values"]
        for it in page.get("items", []):
            if it["name"] == title[:255]:
                return it["id"]
        return None

    def create(self, payload: dict, pdf_path: str) -> tuple[str, bool]:
        """Cria o item, a atualização e anexa o PDF. Devolve (id, criado_agora)."""
        dk = payload["dedupe_key"]
        existing = self.find_existing(payload["board_id"], dk["column"], dk["value"], payload["item_name"])
        if existing:
            return existing, False
        q = """mutation ($board: ID!, $group: String, $name: String!, $vals: JSON) {
          create_item(board_id: $board, group_id: $group, item_name: $name, column_values: $vals) { id } }"""
        item_id = self._gql(q, {"board": payload["board_id"], "group": payload["group_id"] or None,
                                "name": payload["item_name"],
                                "vals": json.dumps(payload["column_values"], ensure_ascii=False)})["create_item"]["id"]
        q = """mutation ($item: ID!, $body: String!) { create_update(item_id: $item, body: $body) { id } }"""
        update_id = self._gql(q, {"item": item_id, "body": payload["update_body"]})["create_update"]["id"]
        if payload.get("file_column"):
            self._upload(f'mutation ($file: File!) {{ add_file_to_column(item_id: {int(item_id)}, '
                         f'column_id: "{payload["file_column"]}", file: $file) {{ id }} }}', pdf_path)
        else:
            self._upload(f"mutation ($file: File!) {{ add_file_to_update(update_id: {int(update_id)}, file: $file) {{ id }} }}",
                         pdf_path)
        return item_id, True

    def _upload(self, mutation: str, pdf_path: str) -> None:
        with open(pdf_path, "rb") as fh:
            r = self._requests.post(FILE_URL, headers={"Authorization": self.headers["Authorization"]},
                                    data={"query": mutation, "map": json.dumps({"pdf": "variables.file"})},
                                    files={"pdf": (Path(pdf_path).name, fh, "application/pdf")}, timeout=60)
        r.raise_for_status()
        body = r.json()
        if body.get("errors") or body.get("error_message"):
            raise RuntimeError(f"Erro ao anexar o PDF: {body.get('errors') or body.get('error_message')}")
