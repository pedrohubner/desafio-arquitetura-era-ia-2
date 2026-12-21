# 0003. Montar o prompt do mais estável para o mais variável, com a data depois do manual

- Status: aceita
- Data: 2026-12-21
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

A fatura subiu de US$ 1,59 para US$ 5,43 por dia (×3,4) a partir de 12/08 com o mesmo volume de chamadas, sem erro nenhum. Em 12/08 (`app/CHANGELOG.md`) a data e a hora atuais, com microssegundos, passaram a ser o começo do system prompt. O cache de prompt do provider é por prefixo: só aproveita os caracteres iniciais idênticos aos de uma chamada dos últimos 5 minutos, a partir de 1.024 tokens, em blocos de 128. Com a data na frente, duas chamadas divergem no ~30º caractere.

Medido no `/admin/calls` da aplicação recebida, duas perguntas seguidas: 1.643 e 1.645 tokens de entrada, `cached_tokens` 0, US$ 0,0045 por chamada. O manual (`MANUAL` em `prompt.py`) tem 5.759 caracteres, ~1.440 tokens, igual em toda chamada.

Restrição: o modelo continua recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. Tirar a data. Viola a restrição.
2. Arredondar a data (por exemplo, para o dia). O prefixo volta a casar dentro do mesmo dia, mas a feature pedia a hora, e qualquer outro dado variável que alguém puser no começo quebra de novo.
3. Ordenar as mensagens do mais estável para o mais variável: manual numa mensagem de sistema idêntica byte a byte, a data e a hora numa segunda mensagem de sistema, a pergunta e o contexto na mensagem do usuário.

## Decisão

Opção 3, em `app/assistant/prompt.py`:

1. `system`: `MANUAL`, sem nada que varie entre chamadas (`system_prompt()`);
2. `system`: `Data e hora atual: <ISO 8601, BRT>` (`clock_message()`);
3. `user`: `TASK: answer`, pergunta (numa linha só), empresa e contexto.

A regra fica escrita no docstring do módulo: nada que varie por chamada entra no manual ou antes dele.

Conta, com os preços do provider (entrada US$ 2,50/M, entrada do cache US$ 0,25/M, saída US$ 10,00/M), para uma chamada típica de ~1.645 tokens de entrada e ~25 de saída:

- antes: 1.645 × 2,50 + 25 × 10 = US$ 0,0044 por chamada;
- depois, com 1.408 tokens do cache: 1.408 × 0,25 + 237 × 2,50 + 25 × 10 = US$ 0,0012 por chamada.

A razão (×3,6) é a mesma ordem do salto da fatura. A latência também cai: o provider soma 0,4 ms por token de entrada que não veio do cache (~0,66 s antes, ~0,1 s depois).

## Consequências

- Chamadas seguidas ao modelo leem ~1.400 tokens do cache do provider; o custo e a latência voltam ao patamar de julho.
- A data passa a ter precisão de segundos (antes, microssegundos): suficiente para prazos de férias.
- O aproveitamento depende de haver chamada ao mesmo modelo nos últimos 5 minutos; em horário de pouco uso, a primeira chamada paga o preço cheio.
- Mudar o manual muda o prefixo de todo mundo (um custo único) e exige subir `PROMPT_VERSION`, que entra na chave do cache de respostas ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)).

## Evidência

- Item: `inc04-prefixo-no-cache-do-provider` (falha na baseline com `cached_tokens` 0; passa na `main`).
- Pela borda (roteiro do avaliador, passo 5): depois de `curl -s -X POST localhost:8090/admin/reset` e das duas perguntas da Daniela, `curl -s "localhost:8090/admin/calls?last=10"` mostra a chamada `answer` mais recente com `cached_tokens: 1408`.
- No Jaeger, o span `chat gpt-fake-large` traz `gen_ai.usage.cache_read.input_tokens`; em `development`, `gen_ai.input.messages` mostra a segunda mensagem de sistema com a data e a hora.
