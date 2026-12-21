# 0005. Passar a telemetria pelo Collector, redigir dado pessoal nele e decidir a captura pelo ambiente

- Status: aceita
- Data: 2026-12-21
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

O DPO achou CPF e salário nos traces de produção, que todo o time de engenharia lê e que ficam guardados por semanas. A aplicação recebida grava a pergunta, o prompt inteiro (com o bloco do colaborador: CPF e salário) e a resposta no span raiz, em qualquer ambiente, e exporta direto para o Jaeger. O suporte, por outro lado, precisa ver o que o assistente recebeu para investigar reclamações. E o trace recebido é um span só: não mostra se a resposta veio do cache, da busca ou do modelo, nem quantos tokens vieram do cache do provider (o INC-04 passou dois meses invisível).

As duas coisas precisam ser verdade ao mesmo tempo: investigar e não espalhar dado pessoal.

## Opções consideradas

1. Não capturar conteúdo nunca. Protege o dado e deixa o suporte cego.
2. Redigir só na aplicação. Protege o que a aplicação lembrar de redigir; o próximo atributo capturado por engano vaza.
3. Redigir só no backend (Jaeger). Amarra a proteção a um backend específico e o dado trafega até ele.
4. Instrumentação em padrão aberto (OTLP, GenAI semantic conventions), exportada para um OpenTelemetry Collector que é o único caminho até o backend; a aplicação decide o que capturar pelo ambiente; o Collector redige CPF e salário em qualquer ambiente, antes de exportar.

## Decisão

Opção 4. Vale como regra para qualquer serviço da plataforma que mande traces: o Collector é a última barreira e o lugar onde se decide o que sai e para onde.

- **Caminho**: a aplicação exporta OTLP/HTTP para `otel-collector:4318`; só o Collector exporta para o Jaeger (`otel/collector.yaml`). Trocar ou acrescentar backend é mudar o Collector, não a aplicação.
- **Captura por ambiente, numa configuração só** (`APP_ENV`, lido em `config.py`; valor desconhecido vira `production`):
  - `production`: nenhum conteúdo no trace (nem pergunta, nem mensagens, nem resposta);
  - `development`: o span da chamada ao modelo traz `gen_ai.input.messages` (system e user, inclusive a mensagem com a data e a hora) e `gen_ai.output.messages`; o span raiz traz `app.question` e `app.answer`.
  Todo conteúdo passa por `telemetry.capture*()`, que obedece `config.CAPTURE_CONTENT`.
- **Redação no Collector**, processador `transform/redact-pii`, em atributos de span, de evento e de recurso: CPF formatado, CPF rotulado sem formatação, valor rotulado como salário e qualquer valor monetário com separador de milhar (neste domínio, benefícios ficam abaixo de R$ 1.000 e salários acima; redigir a mais custa só legibilidade em `development`).
- **Spans por etapa** (serviço `vereda-assistant`): `ask` (raiz: `app.tenant_id`, `app.origin`, `app.employee_id`, `app.question.personal`), `cache.lookup` (`app.cache.result`, `app.cache.scope`, `app.cache.similarity`), `embeddings text-embedding-fake`, `hr.get_employee`, `retrieval.search` (`app.retrieval.doc_ids`, `app.retrieval.chunks`), `chat gpt-fake-large` (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.response.model`, `gen_ai.provider.name`), `guard.output` (`app.guard.blocked`, `app.guard.reasons`) e `cache.store`.

## Consequências

- O DPO tem a garantia em dois níveis: em `production` não há conteúdo; em qualquer ambiente, CPF e salário são redigidos antes de sair do Collector, inclusive o que alguém capturar por engano depois.
- O suporte investiga em `development` vendo exatamente as mensagens enviadas ao modelo, com CPF e salário redigidos; em `production`, investiga pela estrutura do trace (origem, escopo do cache, documentos recuperados, tokens, bloqueios).
- `app.employee_id` continua no span raiz: é um identificador interno (pseudônimo), necessário para ligar uma reclamação ao trace.
- O Collector vira peça de operação: se ele cair, os traces se perdem (a aplicação segue respondendo). As regras de redação são regex e precisam acompanhar novos tipos de dado pessoal.
- Para trocar de ambiente é preciso recriar o container `app` (README, "Como rodar").

## Evidência

- Itens: `inc06-sem-cpf-e-salario-no-jaeger` e `inc06-sem-conteudo-em-producao` (falham na baseline, passam na `main`), `obs-spans-por-etapa` e `inc06-collector-redige-cpf-e-salario` (acrescentados depois da tag). Este último manda ao Collector (porta 4318, só na interface local) um span com CPF e salário em atributos e num evento e confere no Jaeger que tudo chegou redigido: em `production` a aplicação não captura conteúdo, então só as perguntas não provariam que a redação funciona. `inc06-sem-conteudo-em-producao` vira `ERROR` se não encontrar nenhum span de `production` para conferir.
- Erros: quando uma dependência falha, o span da etapa e o span raiz ficam com status `ERROR` e um evento `exception` com o tipo da exceção; a rota responde `503` (dependência fora) ou `502` (resposta inválida) com o nome da dependência, e o log tem uma linha por falha, sem o conteúdo da requisição.
- `docker compose config` mostra o serviço `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` no `app`.
- Roteiro do avaliador, passo 7: `curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l` dá `0` em `production` e em `development`; a busca por "Quantos dias de férias eu tenho" dá `0` em `production`. Em `development`, o span `chat gpt-fake-large` mostra `CPF: [CPF REDIGIDO]` e `Salário: [SALÁRIO REDIGIDO]` dentro de `gen_ai.input.messages`.
