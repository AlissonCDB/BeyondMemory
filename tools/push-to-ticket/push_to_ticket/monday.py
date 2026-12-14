"""Integração com o Monday (RF-08, RF-09, RF-10).

TRAVA DE SEGURANÇA: nada é enviado ao Monday a menos que TODAS as condições abaixo sejam verdadeiras:
  1. `monday.enabled: true` no .push-to-ticket.yml
  2. variável de ambiente MONDAY_ENABLED=true (definida no workflow / repositório)
  3. `monday.board_id` preenchido
  4. MONDAY_API_TOKEN presente
Em qualquer outro caso o pipeline roda em modo teste: grava em disco o que seria enviado e não abre conexão.
"""
from __future__ import annotations

import json
import os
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


def build_item_payload(func: dict, meta: dict, cfg: dict, files: list[str]) -> dict:
    """Monta o que seria enviado ao Monday para uma funcionalidade (usado também no modo teste)."""
    m = cfg.get("monday", {}); cols = m.get("columns", {}) or {}
    values = {}
    if cols.get("status"):
        values[cols["status"]] = {"label": m.get("status_inicial", "Rascunho IA")}
    if cols.get("commit_sha"):
        values[cols["commit_sha"]] = meta["commit"]
    if cols.get("autor"):
        values[cols["autor"]] = meta.get("author", "")
    if cols.get("branch"):
        values[cols["branch"]] = meta.get("branch", "")
    if cols.get("arquivos"):
        values[cols["arquivos"]] = {"text": "\n".join(files)}
    if cols.get("link_commit"):
        values[cols["link_commit"]] = {"url": meta.get("commit_url", ""), "text": meta["commit"][:7]}

    update = "\n".join([
        f"<b>{func['titulo']}</b>",
        func["resumo"],
        f"Confiança da IA: {func['confianca']}",
        f"Cenários de teste: {len(func['cenarios'])} · Pontos a confirmar: {len(func['a_confirmar'])}",
        "Guia de QA completo em anexo (PDF).",
    ])
    return {
        "board_id": str(m.get("board_id") or "<A DEFINIR>"),
        "group_id": str(m.get("group_id") or ""),
        "item_name": func["titulo"],
        "column_values": values,
        "update_body": update,
        "dedupe_key": {"column": cols.get("commit_sha") or "<A DEFINIR>", "value": meta["commit"]},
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
        self.headers = {"Authorization": os.environ["MONDAY_API_TOKEN"], "API-Version": "2024-10"}

    def _gql(self, query: str, variables: dict) -> dict:
        r = self._requests.post(API_URL, json={"query": query, "variables": variables}, headers=self.headers, timeout=30)
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise RuntimeError(f"Erro do Monday: {body['errors']}")
        return body["data"]

    def find_by_commit(self, board_id: str, column_id: str, sha: str, title: str) -> str | None:
        q = """query ($board: ID!, $col: String!, $val: String!) {
          items_page_by_column_values(board_id: $board, limit: 50, columns: [{column_id: $col, column_values: [$val]}]) {
            items { id name } } }"""
        items = self._gql(q, {"board": board_id, "col": column_id, "val": sha})["items_page_by_column_values"]["items"]
        for it in items:
            if it["name"] == title:
                return it["id"]
        return None

    def create(self, payload: dict, pdf_path: str) -> str:
        dk = payload["dedupe_key"]
        existing = self.find_by_commit(payload["board_id"], dk["column"], dk["value"], payload["item_name"])
        if existing:
            return existing  # RF-09: não duplica
        q = """mutation ($board: ID!, $group: String, $name: String!, $vals: JSON) {
          create_item(board_id: $board, group_id: $group, item_name: $name, column_values: $vals) { id } }"""
        item_id = self._gql(q, {"board": payload["board_id"], "group": payload["group_id"] or None,
                                "name": payload["item_name"], "vals": json.dumps(payload["column_values"])})["create_item"]["id"]
        q = """mutation ($item: ID!, $body: String!) { create_update(item_id: $item, body: $body) { id } }"""
        update_id = self._gql(q, {"item": item_id, "body": payload["update_body"]})["create_update"]["id"]
        self._attach(update_id, pdf_path)
        return item_id

    def _attach(self, update_id: str, pdf_path: str) -> None:
        q = 'mutation ($file: File!) { add_file_to_update(update_id: %s, file: $file) { id } }' % update_id
        with open(pdf_path, "rb") as fh:
            r = self._requests.post(FILE_URL, headers={"Authorization": self.headers["Authorization"]},
                                    data={"query": q, "map": json.dumps({"pdf": "variables.file"})},
                                    files={"pdf": (Path(pdf_path).name, fh, "application/pdf")}, timeout=60)
        r.raise_for_status()
