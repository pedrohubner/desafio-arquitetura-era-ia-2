# 0002. Tratar índice e respostas guardadas como derivados da base e invalidá-los pela geração

- Status: aceita
- Data: 2026-12-21
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH removeu o `auxilio-academia` e o assistente continuou oferecendo R$ 80,00 de duas formas: a pergunta já feita vinha do `exact_cache`, e uma pergunta nova vinha do modelo, que recebeu os trechos do documento revogado. A tabela `chunks` mantinha os 2 trechos do documento. A `reindex()` recebida percorre só os documentos que existem: trata documento novo e alterado, e esquece o que deixou de existir. E nenhuma rota de publicação ou remoção toca os caches de respostas, que são tão derivados dos documentos quanto os trechos. O mesmo vale para uma versão alterada: a pergunta já feita continuava com R$ 150,00 depois da publicação de R$ 200,00.

## Opções consideradas

1. Apagar os trechos do documento na rota `DELETE`. Resolve a pergunta nova da remoção, não resolve a pergunta já feita nem a versão alterada, e deixa a regra espalhada pelas rotas.
2. `reindex()` reconcilia o índice com os documentos (inclui a remoção) e as rotas apagam os caches da empresa depois. Resolve, mas uma requisição que leu o índice antigo e grava a resposta depois da limpeza deixa uma resposta velha no cache até a próxima mudança.
3. `reindex()` reconcilia o índice e, se algo mudou, avança uma geração da base da empresa que faz parte da chave do cache ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)). A limpeza das linhas antigas vira faxina.
4. TTL curto no cache. Encurta a janela do erro, não a elimina, e derruba o aproveitamento.

## Decisão

Opção 3.

- `knowledge.reindex()` leva o índice ao estado dos documentos atuais e é idempotente: trechos de `doc_id` que não existe mais são apagados primeiro (`removed` no resumo), sem chamar o provider, para que uma falha ao indexar outro documento não segure uma revogação; documento alterado tem os trechos trocados numa transação; documento sem mudança, ou sem texto indexável e sem trechos antigos, é pulado.
- Toda mudança no índice avança a geração em `knowledge_state` na mesma transação da mudança. Como a geração faz parte do escopo do cache, nenhuma resposta derivada da base anterior volta a ser servida, nem a de pergunta já feita, mesmo que a reindexação pare no meio.
- Uma reindexação por empresa de cada vez: `pg_advisory_xact_lock` por empresa em volta de toda a reindexação. Sem a trava, duas publicações simultâneas do mesmo documento duplicavam os trechos, e duas versões publicadas juntas podiam deixar a mais antiga no índice.
- A publicação é desfeita se a indexação falhar (provider fora, por exemplo): o documento volta à versão anterior, ou some se era novo, e a rota responde `503`. O que está na lista do RH é sempre o que o assistente usa. Repetir um `DELETE` cuja reindexação não terminou conclui a limpeza do índice em vez de responder `404`.
- A requisição lê a geração antes de buscar os trechos. Se a base muda no meio, a resposta é gravada com a geração antiga e nunca é servida.
- As rotas de publicação e remoção chamam `cache.purge_stale()` depois da reindexação, para apagar as linhas de escopos que não são mais o atual. Correção não depende disso; espaço sim.

## Consequências

- Revogar ou alterar um documento vale na próxima pergunta, nova ou repetida.
- Qualquer mudança na base de uma empresa invalida todas as respostas guardadas dela, inclusive as que não tinham relação com o documento alterado. Publicações são raras perto das perguntas; a primeira pergunta de cada tema depois de uma publicação volta a pagar uma chamada ao modelo.
- Uma publicação idêntica à versão atual não muda nada (o `content_hash` é o mesmo) e não invalida o cache.
- O resumo da reindexação no `POST`/`DELETE /admin/documents` ganhou `removed` e `generation` (campos a mais, contrato mantido).

## Evidência

- Itens: `inc03-academia-revogada` e `inc03-documento-alterado` (falham na baseline, passam na `main`).
- `make resilience` (`evals/resilience.py`): revogação com o provider fora, publicação desfeita com o provider fora, `DELETE` repetido depois de uma revogação interrompida, quatro publicações simultâneas sem trechos duplicados e duas versões publicadas juntas com o índice igual à versão gravada.
- Pela borda (roteiro do avaliador, passo 4): depois do `DELETE` do `auxilio-academia`, `ask tok-carlos "Qual o valor do auxílio academia?"` e `ask tok-ana "Como funciona o auxílio academia da empresa?"` respondem "Não encontrei essa informação nos documentos da sua empresa." com `sources` vazio; o `DELETE` responde `"removed": ["auxilio-academia"]`.
- No banco: `docker compose exec -T postgres psql -U vereda -d vereda -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"` não lista mais o `auxilio-academia`; `select * from knowledge_state` mostra a geração avançando a cada mudança.
