# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"
```

## O que foi observado

- A remoção responde `{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}`: o documento sumiu de `documents`, e o resumo da reindexação nem o menciona.
- A pergunta já feita volta com R$ 80,00, `sources: auxilio-academia`, `origin: exact_cache`.
- A pergunta nova ("Como funciona o auxílio academia da empresa?") volta com R$ 80,00 e `origin: model`: o modelo recebeu o trecho do documento revogado.
- A consulta ao banco mostra `auxilio-academia | 2`: os dois trechos continuam na tabela `chunks`.
- Documento alterado: depois de o RH da Boreal publicar o `home-office` com R$ 200,00, `ask tok-daniela "Qual o valor do auxílio home office?"` continua devolvendo R$ 150,00 com `origin: exact_cache` (a reindexação trocou os trechos, mas a resposta derivada da versão antiga continua no cache).

## Causa

Duas metades, as duas em derivados que não acompanham a base:

1. `app/assistant/knowledge.py`, `reindex()` — percorre só os documentos que existem e reindexa os alterados. Trechos de um `doc_id` que deixou de existir nunca são apagados:

   ```python
   documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
   ...
   for doc_id, title, content, doc_hash in documents:
       if indexed.get(doc_id) == doc_hash:
           ...
       conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
   ```

2. `app/assistant/main.py` (`publish_document`, `revoke_document`) e `app/assistant/cache.py` — nada invalida as respostas guardadas quando a base muda. As respostas são derivadas dos documentos tanto quanto os trechos, mas nenhum caminho de publicação ou remoção toca `answer_cache` e `semantic_cache`.

## Correção

[ADR 0002 — Invalidação dos derivados quando a base muda](../adr/0002-invalidacao-de-derivados-da-base.md): a reindexação remove os trechos de documentos que deixaram de existir, troca os trechos de cada documento numa transação e, quando algo muda, avança a geração da base da empresa, que faz parte da chave do cache ([ADR 0001](../adr/0001-chave-e-politica-do-cache-de-respostas.md)).

## Itens da suíte que cobrem o incidente

- `inc03-academia-revogada` (pergunta já feita e pergunta nova depois da remoção)
- `inc03-documento-alterado` (versão nova substitui a antiga, inclusive para a pergunta já feita)
