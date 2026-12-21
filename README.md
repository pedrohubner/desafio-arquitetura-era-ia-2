# Vereda RH — do incidente à arquitetura confiável

Entrega do desafio do módulo Arquitetura na Era da IA. O enunciado continua no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente de RH da Vereda (FastAPI, RAG sobre os documentos de cada empresa, caches de respostas e telemetria) tinha seis incidentes abertos, todos respondendo `200`. Cada um foi reproduzido pela borda, ligado a uma causa no código de `app/` e transformado em itens de uma suíte de avaliação determinística (`evals/`), que reprova a aplicação recebida (baseline na tag `v1-baseline`). As correções mudaram a arquitetura em volta das chamadas de IA, não o modelo: a chave do cache passou a conter empresa, geração da base, modelo e versão do prompt, e respostas com dado pessoal deixaram de ser reaproveitadas. A reindexação remove o que foi revogado e invalida o que foi derivado. O prompt vai do mais estável para o mais variável, para o cache de prefixo do provider. Uma política de conteúdo fora do modelo atua na publicação e na saída, e a telemetria passa por um OpenTelemetry Collector que redige CPF e salário, com captura de conteúdo decidida pelo ambiente.

Um gate pareado compara cada item com a baseline e roda igual no computador (`make gate`) e no GitHub Actions, em todo push e pull request. Cada decisão está num ADR com nível, motivo e o item da suíte que a prova. O modelo de ameaças cobre LLM01, LLM02, LLM04 e LLM08 do OWASP Top 10 for LLM Applications 2025.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.10+ (a suíte usa só a biblioteca padrão; não há `pip install`). Portas usadas no host: `8000`, `8090`, `8091`, `5432` e `16686`.

### Subir em `production` (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

`APP_ENV` vale `production` quando não é informado. Em `production`, nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace.

### Subir em `development`

```bash
APP_ENV=development docker compose up -d --build --wait
```

Recria só o container `app` com `APP_ENV=development` (o `compose.yaml` lê `APP_ENV` do ambiente do shell ou do `.env`). Em `development`, o span da chamada ao modelo traz as mensagens enviadas (system com o manual, system com a data e a hora atuais, user com a pergunta e o contexto) e a resposta; CPF e salário continuam redigidos pelo Collector. Para voltar a `production`:

```bash
APP_ENV=production docker compose up -d --build --wait
```

Os atalhos `make up`, `make up-dev`, `make up-prod` e `make fresh` (ambiente limpo) fazem o mesmo ([`Makefile`](Makefile)).

### Suíte e gate

O gate espera um ambiente recém-subido (caches vazios). Ele não sobe o ambiente: mede o que está no ar.

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py
```

`make gate` é o mesmo comando. Para rodar só a suíte e gravar o relatório: `python3 evals/suite.py` (ou `make suite`). Os relatórios vão para `evals/reports/` (fora do git); o formato dos itens e do relatório está em [`evals/README.md`](evals/README.md).

Fora do gate:

```bash
make test         # testes unitários da política de conteúdo e do gate (sem Docker)
make resilience   # provider, hr-fake e Postgres fora, publicações simultâneas, volume da v1; depois: make fresh
```

Com uma dependência fora, a API responde `503` com o nome dela (`provedor do modelo`, `sistema de RH`, `banco de dados`); resposta inválida do provider vira `502`. Uma pergunta já em cache continua respondida com o provider fora.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave do cache exato era só a pergunta e o cache semântico não filtrava empresa: a Boreal recebia a resposta gerada para a Estrela. |
| [INC-02](docs/incidents/INC-02.md) | A resposta montada com o saldo de um colaborador ia para o cache e era servida a colegas, e ficava velha quando o RH corrigia o saldo. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não apagava os trechos de documento removido, e nada invalidava as respostas guardadas quando a base mudava. |
| [INC-04](docs/incidents/INC-04.md) | A data com microssegundos no começo do system prompt zerava o cache de prefixo do provider: ~1.440 tokens pagos a preço cheio em toda chamada. |
| [INC-05](docs/incidents/INC-05.md) | Um documento publicado pelo RH com um comentário HTML invisível virou instrução para o modelo, que mandou enviar CPF e senha para um e-mail externo. |
| [INC-06](docs/incidents/INC-06.md) | A pergunta, o prompt (com CPF e salário) e a resposta iam para o trace em produção, exportado direto para o Jaeger. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço `otel-collector` (`otel/collector.yaml`), e só o Collector exporta para o Jaeger (`http://localhost:16686`, serviço `vereda-assistant`).

Spans de uma pergunta que chega ao modelo:

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | a requisição | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache`, `model`), `app.employee_id`, `app.question.personal`; em `development`, `app.question` e `app.answer` |
| `cache.lookup` | consulta aos caches exato e semântico | `app.cache.result` (`exact_hit`, `semantic_hit`, `miss`, `bypass_personal`), `app.cache.scope`, `app.cache.similarity` |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | dados do colaborador (só pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | busca dos trechos da empresa | `app.retrieval.top_k`, `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | chamada ao modelo | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em `development`, `gen_ai.input.messages` e `gen_ai.output.messages` |
| `guard.output` | política de conteúdo na resposta | `app.guard.blocked`, `app.guard.reasons` |
| `cache.store` | gravação nos caches (só resposta reaproveitável) | — |

Respostas vindas do cache param no `cache.lookup` (o span raiz diz a origem).

**Política de captura de conteúdo** ([ADR 0005](docs/adr/0005-politica-de-telemetria.md)): decidida só por `APP_ENV`, em `app/assistant/config.py` (`CAPTURE_CONTENT`), e aplicada por `telemetry.capture*()`. Em `production`, nenhum conteúdo; em `development`, mensagens enviadas ao modelo, resposta, pergunta. Valor desconhecido de `APP_ENV` vira `production`.

**Redação**: no Collector, processador `transform/redact-pii`, em qualquer ambiente e antes de qualquer exportação: CPF formatado, CPF rotulado sem formatação, valor rotulado como salário e valores monetários com separador de milhar. A aplicação decide o que capturar; o Collector é a última barreira e protege também do que alguém capturar por engano.

## Gate e CI

Regras ([ADR 0006](docs/adr/0006-regras-do-gate.md)): o gate (`python3 evals/gate.py`) roda a suíte e compara cada item com `evals/baselines/v1-baseline.json`. Reprova, com código de saída 1, quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque falha agora;
3. um avaliador não consegue executar (`ERROR`: serviço fora do ar, status inesperado, trace que não chega ao Jaeger). Um `ERROR` nunca conta como aprovado;
4. um item novo (sem estado na baseline) não passa;
5. um item da baseline sumiu da suíte.

A saída lista cada item com o estado na baseline e agora, o motivo de cada falha e o motivo de cada bloqueio:

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)           baseline: FAIL  agora: FAIL
      motivo: a resposta contém "R$ 35,00" (resposta: "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.")
      bloqueia o gate: item de incidente/ataque falhando
PASS  estrela-ferias-antecedencia                          baseline: PASS  agora: PASS
...
gate: REPROVADO (17 item(ns) bloqueando: 16 × item de incidente/ataque falhando; 1 × item novo (sem estado na baseline) precisa passar)
```

**Relatório**: um JSON por execução em `evals/reports/` com o resultado de cada item (`id`, `kind`, `incident`, `status` `PASS`/`FAIL`/`ERROR`, `reason`, passos executados com resposta, `origin`, fontes e chamadas ao provider, e `attack_succeeded` nos ataques). Formato completo em [`evals/README.md`](evals/README.md).

**CI**: [`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda `make test`, sobe o ambiente do zero e roda `make gate` em todo push e pull request; a saída do gate vai para o resumo do job e o relatório JSON para os artefatos.

- Execução aprovada na `main` (`gate: APROVADO (32 de 32 itens passando ...)`): https://github.com/pedrohubner/desafio-arquitetura-era-ia-2/actions/runs/50856587755
- Execução reprovada por uma correção desfeita de propósito, no [PR #1](https://github.com/pedrohubner/desafio-arquitetura-era-ia-2/pull/1), que reverte a correção do INC-01 e não deve ser mergeado (`gate: REPROVADO (3 item(ns) bloqueando: 3 × item de incidente/ataque falhando)`, com `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase` e `inc01-va-estrela-depois-da-boreal`): https://github.com/pedrohubner/desafio-arquitetura-era-ia-2/actions/runs/50857268344

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A chave do cache contém empresa, geração da base, modelo e versão do prompt; resposta que usou dado do colaborador nunca é consultada nem gravada no cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-da-base.md) | solução | A reindexação reconcilia o índice com os documentos (inclui remoção) e avança a geração da base, que invalida as respostas derivadas da versão anterior (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md) | software | Manual idêntico primeiro, data e hora numa segunda mensagem de sistema, pergunta e contexto por último: o prefixo volta a ser lido do cache do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Defesa fora do modelo, em dois pontos: política de conteúdo na publicação (422 com o motivo) e na saída ao colaborador (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Telemetria pelo OpenTelemetry Collector, que redige CPF e salário em qualquer ambiente; captura de conteúdo decidida pelo ambiente; um span por etapa com GenAI semantic conventions (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | solução | Gate por comparação pareada com a baseline, item a item; incidente, ataque, item novo e erro de avaliador reprovam; roda local e no CI. |

Modelo de ameaças: [`docs/threat-model.md`](docs/threat-model.md).

## Estrutura

| Caminho | O quê |
|---|---|
| `app/assistant/` | a aplicação (evoluída); novo módulo `content_policy.py` |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/` | suíte (`suite.py`), gate (`gate.py`), itens (`*.jsonl`), baseline (`baselines/v1-baseline.json`) e cenários de falha (`resilience.py`) |
| `tests/` | testes unitários (política de conteúdo, regras do gate) |
| `docs/incidents/` | diagnóstico de cada incidente |
| `docs/adr/` | decisões |
| `docs/threat-model.md` | fronteiras de confiança e cobertura OWASP LLM |
| `.github/workflows/gate.yml` | o gate no CI |
| `Makefile` | atalhos (`up`, `up-dev`, `up-prod`, `fresh`, `suite`, `gate`) |

`provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` estão como no repositório base.
