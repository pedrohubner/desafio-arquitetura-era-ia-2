# 0001. Pôr na chave do cache tudo de que a resposta depende e não reaproveitar resposta pessoal

- Status: aceita
- Data: 2026-12-21
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de respostas (exato e semântico) para economizar chamadas ao modelo. Na aplicação recebida, a chave do cache exato é só a pergunta normalizada e o cache semântico procura o vizinho mais próximo em toda a tabela (`app/assistant/cache.py`). Os dois são consultados antes de qualquer etapa que dependa de quem pergunta.

- INC-01: a Boreal recebeu o vale-refeição de R$ 35,00 da Estrela, com `origin: semantic_cache` (frase parecida) e `exact_cache` (mesma frase). A busca de trechos filtra por empresa; o cache, não.
- INC-02: o Carlos recebeu o saldo de 18 dias da Ana (`exact_cache`), e continuou recebendo um saldo antigo depois de o RH corrigir no `hr-fake`. A resposta pessoal foi gravada no cache como se fosse uma resposta de política.

Uma resposta é reaproveitável quando tudo de que ela depende é igual para quem vai recebê-la. Uma resposta de política depende da empresa (a base dela), do estado dessa base, do modelo e do prompt. Uma resposta pessoal depende, além disso, de quem perguntou e do estado do sistema de RH naquele instante.

Restrição: os dois caches continuam existindo e servindo o que pode ser reaproveitado. Desligá-los resolveria os dois incidentes e devolveria o custo do INC-04.

## Opções consideradas

1. Desligar os caches. Resolve INC-01 e INC-02 e reabre o custo; viola a restrição.
2. Pôr a empresa na chave e manter o resto. Resolve o INC-01, mas não o INC-02 (Ana e Carlos são da mesma empresa).
3. Pôr empresa e colaborador na chave de toda resposta. Resolve a troca entre pessoas, mas não o saldo desatualizado (o `hr-fake` muda sem avisar), e acaba com o reaproveitamento das perguntas de política entre colegas, que é o grosso da economia.
4. Escopo de reaproveitamento = empresa + geração da base da empresa + modelo + versão do prompt, e resposta que usou dados do colaborador fora do cache (nem consultada nem gravada).

## Decisão

Opção 4.

- `cache.scope(tenant_id)` = `"{empresa}|g{geração}|{modelo}|{versão do prompt}"`, lido uma vez por requisição, antes da busca dos trechos. A chave exata é `sha256(escopo + pergunta normalizada)`; o semântico filtra `WHERE tenant_id = %s AND scope = %s` antes de ordenar pela distância. A empresa aparece duas vezes (no escopo e na coluna `tenant_id` filtrada explicitamente) para que um erro na montagem do escopo não volte a misturar empresas.
- A geração da base é o que torna a chave sensível a publicação, alteração e remoção de documentos ([ADR 0002](0002-invalidacao-de-derivados-da-base.md)).
- Pergunta pessoal (`hr.is_personal`, com colaborador identificado): `cache.lookup` registra `bypass_personal`, os dados vêm do `hr-fake` a cada pergunta e a resposta não é gravada. A gravação só acontece se `employee is None and not personal` (`app/assistant/main.py`): o critério para gravar é "a resposta não usou dado pessoal", e não a palavra-chave em si.
- Também não é gravada resposta bloqueada pela política de saída ([ADR 0004](0004-defesa-contra-conteudo-hostil.md)).

## Consequências

- Uma resposta gerada para uma empresa nunca é servida a outra; a mesma pergunta de política feita por outro colaborador da mesma empresa continua vindo do cache, sem chamada ao provider.
- Toda pergunta pessoal chega ao modelo: custo de uma chamada `answer` por pergunta pessoal (com o prefixo do prompt cacheado, [ADR 0003](0003-estrutura-do-prompt-para-cache-de-prefixo.md), ~US$ 0,0013). É o preço de a resposta estar sempre certa; o volume de perguntas pessoais é pequeno perto das de política.
- A detecção de pergunta pessoal continua sendo por palavras-chave (defeito fora de escopo). Uma pergunta pessoal sem "eu/meu/minha" não consulta o `hr-fake`, recebe uma resposta genérica de política e pode ser cacheada; ela não vaza dado de ninguém, porque nenhum dado pessoal entrou no prompt.
- Trocar o modelo ou mexer no manual exige mudar `PROMPT_VERSION` em `prompt.py`; as respostas antigas deixam de ser servidas sozinhas.
- O schema de `answer_cache` e `semantic_cache` ganhou `tenant_id` e `scope`. Num volume criado pela v1, as colunas são acrescentadas na subida e as respostas antigas, sem empresa nem escopo, são descartadas.
- A geração da base é um contador por empresa e não identifica a empresa: duas empresas podem estar na mesma geração. Por isso a empresa está explícita no escopo e nos filtros das consultas, e o item `inc01-geracoes-iguais` testa justamente esse caso.

## Evidência

- Itens: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-de-outra-pessoa` (falham na baseline, passam na `main`) e `reg-cache-mesma-empresa` (passa nas duas: `origin` de cache e `answer_calls: 0`). `inc01-geracoes-iguais` (acrescentado depois da tag) iguala as gerações das duas empresas antes de perguntar: passa na `main` e falha tanto na v1 quanto numa reversão que tire só a empresa da chave.
- Pela borda (roteiro do avaliador, passos 2 e 3): `ask tok-bruno "qual é o valor do vale-refeição?"` responde "A Metalúrgica Boreal não oferece vale-refeição." com `origin: model`; `ask tok-carlos "Qual o valor do vale-refeição?"` vem com `origin: exact_cache` e `curl -s "localhost:8090/admin/calls?last=10"` não mostra chamada `answer` nova.
- No Jaeger, o span `cache.lookup` traz `app.cache.scope` e `app.cache.result` (`exact_hit`, `semantic_hit`, `miss` ou `bypass_personal`).
