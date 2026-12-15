# Push-to-Ticket (MVP)

A cada push na branch `dev`, o pipeline lê os arquivos alterados, usa o Claude para separar as mudanças por funcionalidade e gera um **guia de QA em PDF** para cada uma.

**Modo atual: teste local, sem custo de API.** A análise é feita pelo **Claude Code** no seu computador, com o login da sua assinatura do Claude. Cada funcionalidade vira um item no quadro **"Teste Git Actions"** do Monday, com o PDF anexado, assim que as variáveis do Monday forem configuradas no seu Windows (seção "Ativar o Monday"). Cada push também registra o consumo de tokens.

---

## Roteiro do teste (Windows)

### 1. Pré-requisitos (uma vez)

- **Git for Windows** e **Python 3.10+** instalados.
- **Claude Code** instalado. Siga a instalação oficial: https://docs.claude.com/en/docs/claude-code/overview
- Abra um terminal (PowerShell), rode `claude`, faça login com a mesma conta do Claude Desktop e saia (`/exit`).
  Confira com `claude --version`.

> Se existir a variável de ambiente `ANTHROPIC_API_KEY` no seu Windows, o Claude Code usaria a API (cobrada à parte). O pipeline remove essa variável antes de chamar o Claude Code, então o teste sempre usa a sua assinatura.

### 2. Colocar no projeto

Na raiz do seu projeto pessoal, copie do zip:

- `.push-to-ticket.yml`
- a pasta `tools/push-to-ticket/`

Não copie a pasta `github-actions/` para `.github/`: ela é para a opção com API, depois.

### 3. Instalar (no PowerShell, na raiz do projeto)

```powershell
py -3 -m pip install -r tools/push-to-ticket/requirements-local.txt
py -3 tools/push-to-ticket/install_hook.py
```

O instalador:
- cria o gancho `pre-push` do git (dispara a cada push, em segundo plano, sem atrasar o push);
- adiciona `push-to-ticket-output/` ao `.gitignore`;
- confere se as bibliotecas e o Claude Code estão disponíveis.

Faça commit de `.push-to-ticket.yml`, `tools/push-to-ticket/` e `.gitignore` com `[skip-doc]` na mensagem, para esse commit não ser documentado:

```powershell
git add .push-to-ticket.yml tools/push-to-ticket .gitignore
git commit -m "chore: adiciona push-to-ticket [skip-doc]"
```

### 4. Testar

1. Peça ao Antigravity as alterações no projeto e o push para `dev`.
2. O push termina normalmente; a mensagem `push-to-ticket: gerando guias de QA...` aparece na saída do git.
3. Em 1 a 3 minutos, os resultados aparecem em `push-to-ticket-output/<data-hora>-<commit>/`:

| Arquivo | Conteúdo |
|---|---|
| `01-<funcionalidade>.pdf` … | Um guia de QA por funcionalidade |
| `resumo.md` | O que foi gerado |
| `analise.json` | Resposta do Claude já validada |
| `monday_payload.json` | O que seria enviado ao Monday (nada é enviado) |
| `execucao.json` | Arquivos ignorados, sensíveis, erros, duração |

Se nada aparecer, veja `push-to-ticket-output/ultima-execucao.log`.

### O que avaliar no teste

- As funcionalidades foram separadas como você esperava?
- Os cenários de teste fazem sentido para o que o Antigravity mudou?
- Os pontos "A CONFIRMAR" são dúvidas reais (e não coisas que o código já respondia)?
- Algum arquivo sensível ou irrelevante entrou na análise?

---

## Ativar o Monday (quadro "Teste Git Actions")

O `.push-to-ticket.yml` já aponta para o quadro, o grupo "Entradas do pipeline" e as colunas. Falta liberar no seu Windows:

1. No Monday: avatar › **Developers** › **My access tokens** › copie o token.
2. No PowerShell:
   ```powershell
   setx MONDAY_API_TOKEN "cole-o-token-aqui"
   setx MONDAY_ENABLED "true"
   ```
3. Feche e abra o Antigravity (o gancho só enxerga as variáveis novas depois disso).

O token fica só no seu Windows, nunca no repositório. Para travar de novo: `setx MONDAY_ENABLED "false"` e reinicie o Antigravity.

Cada funcionalidade vira um item com: nome, Status "Aguardando homologação", Tipo e Confiança da IA (preenchidos pela IA), Commit, Autor, Branch, Link do commit, Arquivos alterados, Data do push, Tokens usados, Custo equivalente em USD e o PDF na coluna **Guia de QA**. Rodar o mesmo push de novo não duplica itens.

## Consumo de tokens

A cada push o pipeline registra quanto a IA consumiu:

- `push-to-ticket-output/custos.csv`: uma linha por push (abre direto no Excel), com tokens de entrada, saída, cache, total, **custo equivalente na API em USD**, duração e resultado;
- `execucao.json` e `resumo.md` de cada execução;
- colunas "Tokens usados" e "Custo equivalente API em USD" no Monday, rateadas entre as funcionalidades do push pelo tamanho do diff.

No modo Claude Code (assinatura) esse custo **não é cobrado**: é o valor que o próprio Claude Code calcula para a mesma análise pela API, útil para a equipe decidir se a API compensa.

## Detalhes

- **Gancho pre-push:** o git não tem gancho "depois do push", então o processo começa logo antes do envio, em segundo plano. Se o push for recusado pelo GitHub, o guia é gerado mesmo assim.
- **Pular um push:** coloque `[skip-doc]` na mensagem dos commits. O push só é pulado se **todos** os commits tiverem a marcação.
- **Desinstalar:** `py -3 tools/push-to-ticket/install_hook.py --remove`
- **Rodar à mão para o último commit:**
  ```powershell
  $env:PYTHONPATH="tools/push-to-ticket"; py -3 -m push_to_ticket.main --before HEAD~1 --after HEAD --branch dev
  ```
- **Privacidade:** o Claude Code roda numa pasta temporária vazia e sem ferramentas; ele só recebe o diff (sem `.env`, chaves e com tokens mascarados).

## Configuração (`.push-to-ticket.yml`)

| Chave | Para que serve |
|---|---|
| `branches` | Branches que disparam o processo (`dev`) |
| `skip_marker` | Marcação no commit que pula a documentação |
| `exclude` | Arquivos ignorados (glob) |
| `sensitive` | Arquivos nunca enviados à IA |
| `limits` | Tamanho máximo do diff por arquivo e total |
| `ai.provider` | `claude-code` (local, assinatura) ou `api` (chave, cobrada por uso) |
| `ai.claude_code_model` | Vazio = padrão do Claude Code; ou `sonnet`, `opus` |
| `email.*` | Envio por e-mail (desligado) |
| `monday.*` | Monday (travado) |

## Depois do teste

- **Opção API / GitHub Actions:** copie `github-actions/push-to-ticket.yml` para `.github/workflows/`, crie o secret `ANTHROPIC_API_KEY`. O workflow força `ai.provider = api`.
- **E-mail:** preencha os secrets `SMTP_*` e `email.enabled: true` (só funciona no modo GitHub Actions ou com as variáveis definidas no seu Windows).
- **Monday:** quatro travas, todas precisam estar abertas: `monday.enabled: true`, variável `MONDAY_ENABLED=true`, `monday.board_id` e colunas preenchidos, e `MONDAY_API_TOKEN`. Colunas esperadas: Status ("Rascunho IA"), Commit SHA, Autor, Branch, Arquivos alterados, Link do commit.

## Testes automatizados

```powershell
py -3 -m pip install pytest
$env:PYTHONPATH="tools/push-to-ticket"; py -3 -m pytest tools/push-to-ticket/tests -q
```

Os testes criam repositórios temporários, simulam o Claude Code e bloqueiam qualquer chamada de rede.

## Limitações conhecidas

- Arquivos renomeados aparecem como um removido e um novo.
- Diff acima do limite é cortado (o PDF avisa) em vez de resumido em partes.
