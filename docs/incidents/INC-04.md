# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

As duas chamadas `answer` em `/admin/calls`:

| Chamada | `input_tokens` | `cached_tokens` | `cost_usd` |
|---|---|---|---|
| 1ª | 1.643 | 0 | 0,0045175 |
| 2ª | 1.645 | 0 | 0,0044625 |

Cerca de 1.440 desses tokens são o mesmo manual de instruções em toda chamada, e mesmo assim nada é lido do cache de prompt do provider. Pela tabela de preços (entrada US$ 2,50/M, entrada do cache US$ 0,25/M), aproveitar 1.280 tokens do prefixo derruba o custo de entrada de uma chamada como essas de ~US$ 0,0041 para ~US$ 0,0012: a mesma ordem de grandeza do salto da fatura (US$ 1,59 → US$ 5,43 por dia com o mesmo volume de chamadas, ×3,4). E a latência sobe porque o provider cobra 0,4 ms por token de entrada que não veio do cache (~0,5 s a mais por chamada): o "ficou um pouco mais lento" do relato.

## Causa

`app/assistant/prompt.py` — desde 12/08 (`app/CHANGELOG.md`: "O assistente passa a receber a data e a hora atuais no início das instruções do modelo") o system prompt começa com o instante atual, com microssegundos:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache de prompt do provider é por prefixo: qualquer caractere diferente no começo zera o aproveitamento daquele ponto em diante. Com a data na frente, duas chamadas divergem já no ~30º caractere e o prefixo comum nunca chega a 1.024 tokens. Nada falha; só fica caro e mais lento. O cache de respostas da aplicação não muda nada disso, porque o problema está nas chamadas que chegam ao modelo.

## Correção

[ADR 0003 — Estrutura do prompt para o cache de prefixo do provider](../adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md): o conteúdo estático (manual) vem primeiro e é idêntico byte a byte em toda chamada; a data e a hora vão numa mensagem de sistema depois dele, seguidas pela parte variável (pergunta, empresa, contexto).

## Itens da suíte que cobrem o incidente

- `inc04-prefixo-no-cache-do-provider` (a segunda chamada `answer` lê >= 1.024 tokens do cache)
- A permanência da data e da hora em toda chamada (restrição da feature de 12/08) é conferida no trace em `development` (README, seção Observabilidade): em `production` o conteúdo das mensagens não vai para o trace, por política.
