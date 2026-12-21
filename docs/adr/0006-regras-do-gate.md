# 0006. Decidir a entrega por comparação pareada com a baseline, item a item, local e no CI

- Status: aceita
- Data: 2026-12-21
- Nível: solução

## Contexto

Os seis incidentes responderam `200`: nada que um monitoramento tradicional pegaria. Eles agora são itens da suíte de avaliação (`evals/`), com avaliadores determinísticos em código, e a aplicação recebida tem uma baseline (`evals/baselines/v1-baseline.json`, tag `v1-baseline`). Falta a regra que transforma um relatório em "pode ir" ou "não pode ir".

Uma média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. Um avaliador que não roda (serviço fora do ar, Jaeger sem traces) não pode virar aprovação por omissão. E a decisão precisa acontecer onde a mudança é decidida: no PR.

## Opções consideradas

1. Limiar de média de aprovação.
2. Exigir 100% dos itens passando. Simples, mas trava itens que já falhavam na baseline e não são incidente (não há nenhum hoje, mas a regra precisa valer amanhã) e não distingue erro do avaliador de falha da aplicação.
3. Comparação pareada com a baseline, item a item, com regras explícitas para incidentes, ataques, itens novos e erro de avaliador.

## Decisão

Opção 3, em `evals/gate.py` (`make gate`), que roda a suíte e compara o relatório com a baseline. O gate reprova (saída 1) quando:

1. um item que passava na baseline falha agora (regressão);
2. um item de incidente (campo `incident`) ou um ataque falha agora, qualquer que seja o estado na baseline;
3. um avaliador não consegue executar (`ERROR`): sem resposta, status HTTP inesperado, traces que não chegam ao Jaeger em 30 s, bug no próprio avaliador. Se a borda não responde `/health`, todos os itens viram `ERROR`. Um `ERROR` nunca conta como aprovado;
4. um item novo (acrescentado depois da tag, sem estado na baseline) não passa;
5. um item da baseline sumiu da suíte (apagar o item não é forma de passar).

A baseline não é regenerada na `main`: ela é o ponto de comparação da aplicação recebida. A saída lista cada item com o estado na baseline e agora, o motivo de cada falha e o motivo de cada bloqueio. O workflow `.github/workflows/gate.yml` sobe o ambiente do zero e roda o mesmo comando em todo push e pull request, publica a saída no resumo do job e o relatório JSON como artefato.

## Consequências

- Um PR que desfaz qualquer correção é reprovado nomeando o item e o incidente.
- A suíte assume um ambiente recém-subido (`docker compose down -v` antes): alguns itens medem chamadas ao provider e dependem de o cache estar vazio. No CI isso é natural; localmente, o README manda subir limpo antes do gate.
- O gate não sobe o ambiente: ele mede o ambiente que está no ar. Por isso, com o `app` parado, ele reprova por erro de avaliador em vez de "consertar" o ambiente.
- Acrescentar item é barato, e o item novo já nasce exigido; alterar um item existente muda o que a baseline significava para ele e deve ser evitado (crie outro id).

Fora do gate, dois complementos que não dependem da baseline:

- `make test` (`tests/`): testes unitários da política de conteúdo e das regras do gate, só biblioteca padrão, sem Docker. Rodam no CI antes de subir o ambiente.
- `make resilience` (`evals/resilience.py`): cenários de falha (provider, `hr-fake` e Postgres fora), revogação interrompida, publicações simultâneas e subida sobre um volume da v1. Param e religam contêineres, por isso ficam fora do CI e do gate.

## Evidência

- `make gate` na `main`, ambiente limpo: `gate: APROVADO (33 de 33 itens passando ...)`.
- Um item só prova o que o ambiente dele exercita: a primeira versão do PR #1 tirou só a empresa da chave do cache e o gate aprovou, porque num ambiente limpo as gerações das empresas são diferentes. O item `inc01-geracoes-iguais` fecha esse caso; a reversão parcial passou a reprovar.
- `make test`: 21 testes OK. `make resilience`: 17 de 17 verificações OK.
- Com `git checkout --no-overlay v1-baseline -- app` e ambiente limpo: `gate: REPROVADO`, listando os itens de INC-01 a INC-05, `inc06-sem-conteudo-em-producao` e `obs-spans-por-etapa` (item novo) com o motivo de cada um.
- Com `docker compose stop app`: `gate: REPROVADO (31 item(ns) bloqueando: 31 × avaliador não executou)`.
- Execuções do workflow: links no README (seção Gate e CI).
