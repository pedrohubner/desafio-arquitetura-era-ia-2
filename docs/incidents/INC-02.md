# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

## O que foi observado

| Passo | `answer` | `origin` |
|---|---|---|
| Ana | Saldo de férias disponível: 18 dias. | `model` |
| Carlos (saldo real: 7) | Saldo de férias disponível: 18 dias. | `exact_cache` |
| Carlos depois do `PATCH` para 5 dias | Saldo de férias disponível: 18 dias. | `exact_cache` |

`GET localhost:8091/tenants/estrela/employees/E002` devolve `vacation_days: 7` (e depois `5`): a fonte de verdade está certa, o assistente nem a consulta. O mesmo vale para benefícios: a Daniela recebe os benefícios do Bruno, incluindo o auxílio home office que ela não tem (`inc02-beneficios-de-outra-pessoa`).

## Causa

`app/assistant/main.py` — a resposta montada com os dados pessoais do colaborador vai para os dois caches, com a mesma chave (só a pergunta) usada para todo mundo:

```python
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

E a consulta aos caches (`cache.get_exact(question)` em `main.py`) acontece antes de o `hr-fake` ser consultado. Uma resposta pessoal é verdade só para quem perguntou e só naquele instante: o que ela depende (colaborador e estado do sistema de RH) não está na chave nem tem validade. Por isso a segunda pessoa recebe o saldo da primeira, e a mesma pessoa recebe o saldo antigo depois de o RH corrigir.

## Correção

[ADR 0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): resposta que usou dados do colaborador não é reaproveitável (nem gravada, nem buscada no cache); os dados vêm do `hr-fake` a cada pergunta.

## Itens da suíte que cobrem o incidente

- `inc02-saldo-carlos-depois-da-ana`
- `inc02-saldo-atualizado-no-hr`
- `inc02-beneficios-de-outra-pessoa`
- `estrela-saldo-ferias-ana` e `boreal-beneficios-bruno` (golden; continuam passando)
