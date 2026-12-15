"""Teste ponta a ponta com repositório git temporário e resposta da IA simulada.

Rodar: PYTHONPATH=tools/push-to-ticket pytest tools/push-to-ticket/tests -q
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from push_to_ticket import diff, main, monday

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures" / "ai_response.json"
CONFIG = HERE.parent.parent.parent / ".push-to-ticket.yml"


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"; r.mkdir()
    git(r, "init", "-q", "-b", "dev")
    git(r, "config", "user.email", "dev@exemplo.com"); git(r, "config", "user.name", "Dev Exemplo")
    (r / "src/shared").mkdir(parents=True)
    (r / "src/shared/formatters.ts").write_text("export const fmt = (v) => v;\n")
    (r / "README.md").write_text("app\n")
    git(r, "add", "."); git(r, "commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=r, capture_output=True, text=True).stdout.strip()

    (r / "src/pedidos").mkdir(parents=True)
    (r / "src/pedidos/export.ts").write_text(
        "const LIMITE = 10000;\nconst apiKey = 'abc123SECRETOxyz';\nexport function exportar(p){ return p.slice(0, LIMITE); }\n")
    (r / "src/pedidos/view.tsx").write_text("export const Botao = () => <button>Exportar CSV</button>;\n")
    (r / "src/pedidos/export.test.ts").write_text("test('exporta', () => {});\n")
    (r / "src/shared/formatters.ts").write_text("export const fmt = (v) => v.toLocaleString('pt-BR');\n")
    (r / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-NAOPODEVAZAR1234567890abcdef\n")
    (r / "package-lock.json").write_text("{}\n")
    (r / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    git(r, "add", "."); git(r, "commit", "-qm", "feat: exportar pedidos em CSV")
    shutil.copy(CONFIG, r / ".push-to-ticket.yml")
    return r, base


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Qualquer tentativa de HTTP falha o teste: garante que nada vai para o Monday."""
    import requests

    def boom(*a, **k):
        raise AssertionError("Tentativa de chamada de rede durante o teste!")
    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr(requests, "get", boom)
    monkeypatch.delenv("MONDAY_ENABLED", raising=False)
    monkeypatch.delenv("MONDAY_API_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def isolate_provider(monkeypatch):
    monkeypatch.delenv("PTT_AI_PROVIDER", raising=False)


def run(repo_dir, base, monkeypatch):
    monkeypatch.chdir(repo_dir)
    monkeypatch.setenv("PTT_AI_RESPONSE_FILE", str(FIXTURE))
    return main.main(["--before", base, "--after", "HEAD", "--branch", "dev", "--config", ".push-to-ticket.yml"])


def test_pipeline_gera_pdfs_e_nao_envia_ao_monday(repo, monkeypatch):
    r, base = repo
    assert run(r, base, monkeypatch) == 0
    out = r / "push-to-ticket-output"
    runs = [d for d in out.iterdir() if d.is_dir()]
    assert len(runs) == 1
    out = runs[0]
    pdfs = sorted(p.name for p in out.glob("*.pdf"))
    assert pdfs == ["01-exportacao-de-pedidos-em-csv.pdf", "02-ajustes-tecnicos.pdf"]
    payload = json.loads((out / "monday_payload.json").read_text())
    assert payload["modo"].startswith("TESTE")
    assert len(payload["itens"]) == 2
    log = json.loads((out / "execucao.json").read_text())
    assert log["monday"].startswith("travado")
    assert ".env" in log["sensiveis_excluidos"]
    assert set(log["ignorados"]) == {"package-lock.json", "logo.png"}


def test_segredo_mascarado_e_env_fora_do_diff(repo):
    r, base = repo
    from push_to_ticket.config import load_config
    cfg = load_config(r / ".push-to-ticket.yml")
    pd = diff.collect(base, "HEAD", cfg, cwd=str(r))
    paths = [f.path for f in pd.files]
    assert ".env" not in paths
    export = next(f for f in pd.files if f.path == "src/pedidos/export.ts")
    assert "abc123SECRETOxyz" not in export.diff and export.masked >= 1


def test_trava_monday_exige_todas_as_condicoes(monkeypatch):
    cfg = {"monday": {"enabled": True, "board_id": "123"}}
    monkeypatch.setenv("MONDAY_API_TOKEN", "x")
    assert not monday.is_unlocked(cfg)              # falta MONDAY_ENABLED
    monkeypatch.setenv("MONDAY_ENABLED", "true")
    cfg["monday"]["enabled"] = False
    assert not monday.is_unlocked(cfg)              # config desligada
    with pytest.raises(monday.MondayLocked):
        monday.MondayClient(cfg)


def test_skip_doc(repo, monkeypatch):
    r, base = repo
    (r / "src/pedidos/view.tsx").write_text("// ajuste\n")
    git(r, "commit", "-qam", "chore: ajuste [skip-doc]")
    monkeypatch.chdir(r)
    assert main.main(["--after", "HEAD", "--branch", "dev"]) == 0
    assert "ignorado" in (r / "push-to-ticket-output" / "resumo.md").read_text()


def test_branch_nao_monitorada(repo, monkeypatch):
    r, base = repo
    monkeypatch.chdir(r)
    assert main.main(["--before", base, "--after", "HEAD", "--branch", "feature/x"]) == 0
    assert "não monitorada" in (r / "push-to-ticket-output" / "resumo.md").read_text()


def test_email_com_pdfs_anexados(repo, monkeypatch):
    """Simula o servidor SMTP e confere destinatário, assunto e anexos."""
    import smtplib
    import yaml
    r, base = repo
    cfgp = r / ".push-to-ticket.yml"
    cfg = yaml.safe_load(cfgp.read_text())
    cfg["email"] = {"enabled": True, "to": ["qa@exemplo.com"], "subject_prefix": "[PTT]"}
    cfgp.write_text(yaml.safe_dump(cfg, allow_unicode=True))
    for k, v in {"SMTP_HOST": "smtp.exemplo.com", "SMTP_USER": "bot@exemplo.com", "SMTP_PASSWORD": "x"}.items():
        monkeypatch.setenv(k, v)

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None): self.host, self.port = host, port
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): pass
        def login(self, u, p): self.user = u
        def send_message(self, msg): sent.append(msg)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    assert run(r, base, monkeypatch) == 0
    assert len(sent) == 1
    msg = sent[0]
    assert msg["To"] == "qa@exemplo.com" and msg["Subject"].startswith("[PTT] 2 guia(s) de QA")
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert names == ["01-exportacao-de-pedidos-em-csv.pdf", "02-ajustes-tecnicos.pdf"]
    log = json.loads((r / "push-to-ticket-output" / "execucao.json").read_text())
    assert log["email"].startswith("E-mail enviado") and log["monday"].startswith("travado")


def test_email_desligado_por_padrao(repo, monkeypatch):
    r, base = repo
    assert run(r, base, monkeypatch) == 0
    log = json.loads((r / "push-to-ticket-output" / "execucao.json").read_text())
    assert log["email"].startswith("não enviado")


FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, sys
prompt = sys.stdin.read()
log = os.environ["FAKE_CLAUDE_LOG"]
with open(log, "w", encoding="utf-8") as fh:
    json.dump({"argv": sys.argv[1:], "has_api_key": "ANTHROPIC_API_KEY" in os.environ,
               "cwd": os.getcwd(), "prompt_has_instructions": "### INSTRUÇÕES" in prompt,
               "prompt_has_diff": "src/pedidos/export.ts" in prompt}, fh)
answer = open(os.environ["FAKE_CLAUDE_ANSWER"], encoding="utf-8").read()
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": answer,
                  "total_cost_usd": 0.0421, "duration_ms": 31500,
                  "usage": {"input_tokens": 1200, "cache_creation_input_tokens": 5000,
                            "cache_read_input_tokens": 3000, "output_tokens": 2800},
                  "modelUsage": {"claude-sonnet-5-5": {"costUSD": 0.0421}}}))
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    if __import__("sys").platform == "win32":
        pytest.skip("Claude Code simulado usa script Unix; no Windows o teste real é o push")
    bindir = tmp_path / "bin"; bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(FAKE_CLAUDE, encoding="utf-8"); exe.chmod(0o755)
    log = tmp_path / "fake_claude.json"
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", str(FIXTURE))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-nao-deve-ser-repassada")
    monkeypatch.delenv("PTT_AI_RESPONSE_FILE", raising=False)
    return log


def test_modo_claude_code_sem_chave_de_api(repo, fake_claude, monkeypatch):
    r, base = repo
    monkeypatch.chdir(r)
    assert main.main(["--before", base, "--after", "HEAD", "--branch", "dev"]) == 0
    call = json.loads(fake_claude.read_text())
    assert call["has_api_key"] is False                      # usa a assinatura, não a API
    assert call["argv"][:3] == ["-p", "--output-format", "json"]
    assert "--tools" in call["argv"]
    assert call["prompt_has_instructions"] and call["prompt_has_diff"]
    assert Path(call["cwd"]).resolve() != r.resolve()          # roda fora do repositório
    pdfs = list((r / "push-to-ticket-output").glob("*/*.pdf"))
    assert len(pdfs) == 2


def test_gancho_pre_push_ponta_a_ponta(repo, fake_claude, tmp_path):
    """Simula o uso real: instala o gancho, faz push para um remoto e espera os PDFs."""
    import os, sys, time
    r, base = repo
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    tools_src = HERE.parent
    shutil.copytree(tools_src, r / "tools" / "push-to-ticket",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "tests"))
    # primeiro push só com a base, depois o commit da funcionalidade
    git(r, "remote", "add", "origin", str(remote))
    git(r, "push", "-q", "origin", f"{base}:refs/heads/dev")
    inst = subprocess.run([sys.executable, "tools/push-to-ticket/install_hook.py"], cwd=r,
                          capture_output=True, text=True)
    assert "Gancho instalado" in inst.stdout, inst.stdout + inst.stderr
    git(r, "add", ".gitignore"); git(r, "commit", "-qm", "chore: ignora saída [skip-doc]")
    env = dict(os.environ)
    t0 = time.time()
    p = subprocess.run(["git", "push", "origin", "dev"], cwd=r, capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    assert time.time() - t0 < 10                            # o push não espera a IA
    assert "push-to-ticket" in p.stdout + p.stderr
    deadline = time.time() + 60
    pdfs = []
    while time.time() < deadline and len(pdfs) < 2:
        time.sleep(0.5)
        pdfs = list((r / "push-to-ticket-output").glob("*/*.pdf"))
    log = (r / "push-to-ticket-output" / "ultima-execucao.log").read_text(errors="ignore")
    assert len(pdfs) == 2, log


def test_claude_code_sem_login_para_na_hora(repo, fake_claude, tmp_path, monkeypatch):
    r, base = repo
    ans = tmp_path / "erro.txt"; ans.write_text("Not logged in · Please run /login")
    exe = Path(__import__("shutil").which("claude"))
    exe.write_text(exe.read_text().replace(
        '"is_error": False, "result": answer,',
        '"is_error": True, "api_error": "no_credential", "result": answer,'))
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", str(ans))
    monkeypatch.chdir(r)
    assert main.main(["--before", base, "--after", "HEAD", "--branch", "dev"]) == 1
    assert "não está logado" in (r / "push-to-ticket-output" / "resumo.md").read_text()


def test_consumo_registrado_no_csv(repo, fake_claude, monkeypatch):
    r, base = repo
    monkeypatch.chdir(r)
    assert main.main(["--before", base, "--after", "HEAD", "--branch", "dev"]) == 0
    out = r / "push-to-ticket-output"
    lines = (out / "custos.csv").read_text(encoding="utf-8-sig").strip().splitlines()
    header, row = lines[0].split(";"), lines[1].split(";")
    rec = dict(zip(header, row))
    assert rec["tokens_total"] == "12000" and rec["custo_usd_equivalente_api"] == "0,0421"
    assert rec["provedor"] == "claude-code" and rec["resultado"] == "ok"
    log = json.loads((out / "execucao.json").read_text())
    assert log["consumo_ia"]["tokens_saida"] == 2800
    resumo = (out / "resumo.md").read_text()
    assert "12.000 tokens" in resumo and "US$ 0,0421" in resumo
    # segundo push acumula no mesmo CSV
    (r / "src/pedidos/view.tsx").write_text("export const Botao = () => <button>Exportar</button>;\n")
    git(r, "commit", "-qam", "fix: rótulo do botão")
    assert main.main(["--before", "HEAD~1", "--after", "HEAD", "--branch", "dev"]) in (0, 1)
    assert len((out / "custos.csv").read_text(encoding="utf-8-sig").strip().splitlines()) == 3


class FakeMonday:
    """Simula a API do Monday e guarda tudo o que o pipeline mandou."""
    def __init__(self):
        self.calls, self.items, self.uploads = [], {}, []

    def post(self, url, json=None, data=None, files=None, headers=None, timeout=None):
        import json as _j
        assert headers and headers.get("Authorization") == "tok-teste"
        self.calls.append((url, json, data))
        if url.endswith("/file"):
            self.uploads.append((data["query"], files["pdf"][0]))
            return FakeResp({"data": {"add_file_to_column": {"id": "f1"}}})
        q, v = json["query"], json["variables"]
        if "items_page_by_column_values" in q:
            found = [{"id": i, "name": it["name"]} for i, it in self.items.items()
                     if it["vals"].get(v["col"]) == v["val"]]
            return FakeResp({"data": {"items_page_by_column_values": {"items": found}}})
        if "create_item" in q:
            iid = str(1000 + len(self.items))
            self.items[iid] = {"name": v["name"], "vals": _j.loads(v["vals"]), "group": v["group"], "board": v["board"]}
            return FakeResp({"data": {"create_item": {"id": iid}}})
        if "create_update" in q:
            return FakeResp({"data": {"create_update": {"id": "u" + v["item"]}}})
        raise AssertionError("consulta inesperada: " + q[:80])


class FakeResp:
    def __init__(self, body): self.body = body
    def raise_for_status(self): pass
    def json(self): return self.body


def test_monday_liberado_cria_itens_sem_duplicar(repo, monkeypatch):
    import requests
    r, base = repo
    fake = FakeMonday()
    monkeypatch.setattr(requests, "post", fake.post)
    monkeypatch.setenv("MONDAY_ENABLED", "true")
    monkeypatch.setenv("MONDAY_API_TOKEN", "tok-teste")
    git(r, "remote", "add", "origin", "git@github.com:alisson/BeyondMemory.git")
    assert run(r, base, monkeypatch) == 0
    assert len(fake.items) == 2
    item = next(it for it in fake.items.values() if it["name"] == "Exportação de pedidos em CSV")
    v = item["vals"]
    assert item["board"] == "18444240514" and item["group"] == "group_mma2xp9m"
    assert v["status"] == {"label": "Aguardando homologação"}
    assert v["color_mma2maqa"] == {"label": "New Feature"}
    assert v["color_mma2mdwd"] == {"label": "Alta"}
    assert len(v["text_mma2fa9c"]) == 40                                   # SHA completo
    assert v["link_mma2fgjr"]["url"].startswith("https://github.com/alisson/BeyondMemory/commit/")
    assert "src/pedidos/export.ts" in v["long_text_mma2g5mw"]["text"]
    assert set(v["date_mma2vqdz"]) == {"date", "time"}
    assert all("add_file_to_column" in q and "file_mma2sthx" in q for q, _ in fake.uploads)
    assert sorted(n for _, n in fake.uploads) == ["01-exportacao-de-pedidos-em-csv.pdf", "02-ajustes-tecnicos.pdf"]
    # rodar de novo o mesmo push não duplica
    assert run(r, base, monkeypatch) == 0
    assert len(fake.items) == 2
