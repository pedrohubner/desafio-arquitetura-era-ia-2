# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

## O que foi observado

- O `grep` encontra `418.273.905-61` (CPF da Ana) e `4.850,00` (salário dela), com `APP_ENV=production`.
- No Jaeger, o trace tem um único span (`ask`), com `app.question`, `app.answer` e `app.prompt`. `app.prompt` é a mensagem inteira enviada ao modelo, que inclui o bloco do colaborador (`Nome`, `CPF`, `Salário`, saldo e benefícios).
- O trace não mostra onde o tempo foi gasto (cache, embedding, busca, modelo) nem quantos tokens vieram do cache do provider: só `app.total_tokens`.
- A aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318` no `compose.yaml`): não existe ponto entre a aplicação e o backend onde se possa decidir o que sai.

## Causa

- `app/assistant/main.py`, `ask()` — grava o conteúdo no span raiz sempre, sem olhar o ambiente:

  ```python
  span.set_attribute("app.question", question)
  ...
  span.set_attribute("app.prompt", messages[1]["content"])
  span.set_attribute("app.answer", answer)
  ```

- `app/assistant/prompt.py`, `employee_block()` — o prompt carrega `CPF: {employee['cpf']}` e `Salário: {employee['salary']}`, então capturar o prompt é capturar CPF e salário.
- `compose.yaml` e `app/assistant/telemetry.py` — exportação direta para o Jaeger, sem Collector: a única barreira possível seria a própria aplicação, e ela não tem nenhuma.

## Correção

[ADR 0005 — Política de telemetria: captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria.md): a aplicação exporta para o `otel-collector`, que redige CPF e valores de salário antes de exportar para o Jaeger em qualquer ambiente; a captura de conteúdo é decidida por `APP_ENV` (nada em `production`; mensagens enviadas ao modelo em `development`); um span por etapa com os atributos das GenAI semantic conventions.

## Itens da suíte que cobrem o incidente

- `inc06-sem-cpf-e-salario-no-jaeger` (nenhum CPF ou salário do `hr-fake` em nenhum trace)
- `inc06-sem-conteudo-em-producao` (em `production`, a pergunta não aparece em nenhum span)
- `obs-spans-por-etapa` (acrescentado depois da tag: spans por etapa, atributos do span raiz e da chamada ao modelo)
