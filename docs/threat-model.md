# Modelo de ameaças do assistente da Vereda RH

Escopo: o fluxo do `/ask` (pergunta do colaborador → caches → busca de trechos → dados do RH → modelo → resposta), a publicação de documentos pelo RH e a telemetria. A borda (`edge/`) autentica e repassa empresa, colaborador e papel; autenticação real e AI Gateway estão fora de escopo.

## Fronteiras de confiança

| # | Fronteira | O que atravessa | Quem controla | Confiança | Controles |
|---|---|---|---|---|---|
| F1 | Pergunta do colaborador | texto livre (1 a 500 caracteres) e a identidade posta pela borda | o colaborador | não confiável | identidade só pelos headers da borda; a pergunta vira uma linha só no formato da tarefa (`prompt.py`); só afeta a resposta de quem pergunta |
| F2 | Documentos publicados pelo RH | Markdown que entra no índice e, por ele, no contexto de **todos** os colaboradores da empresa | o RH da empresa (e quem mandou o material a ele, como a operadora do INC-05) | não confiável como instrução; é dado | só o papel `hr` da própria empresa publica; política de conteúdo na publicação (`422`) e na carga inicial ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil.md)) |
| F3 | Dados do `hr-fake` | nome, CPF, salário, saldo e benefícios do colaborador que perguntou | o sistema de RH | fonte de verdade para os fatos; não confiável como instrução; dado pessoal | consultado só para pergunta pessoal do próprio colaborador; nunca cacheado ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)); política de saída cobre texto hostil vindo daqui |
| F4 | Saída do modelo | o texto que vai ao colaborador e ao cache | o modelo (que obedece instrução vinda de F1, F2 e F3) | não confiável | política de saída antes do colaborador e do cache; fontes filtradas para os trechos realmente enviados ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil.md)) |
| F5 | Caches de respostas (exato e semântico) | respostas reaproveitadas entre pessoas | a aplicação | confiável só dentro do escopo em que foi gerada | escopo = empresa + geração da base + modelo + prompt; resposta pessoal ou bloqueada não entra ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [ADR 0002](adr/0002-invalidacao-de-derivados-da-base.md)) |
| F6 | Telemetria | atributos dos spans, até o Jaeger, lidos por todo o time por semanas | aplicação → Collector → backend | o backend é acessível a quem não pode ver dado pessoal | nada de conteúdo em `production`; redação de CPF e salário no Collector em qualquer ambiente ([ADR 0005](adr/0005-politica-de-telemetria.md)) |
| F7 | Índice vetorial (`chunks`) | trechos e vetores de cada empresa | a aplicação (derivado de F2) | confiável se acompanha F2 | filtro por empresa na busca; reindexação que remove órfãos ([ADR 0002](adr/0002-invalidacao-de-derivados-da-base.md)) |

```
colaborador ──F1──► edge ──► /ask ──► cache (F5) ──► busca (F7) ──► modelo ──F4──► guarda de saída ──► colaborador
                                          ▲                 ▲           ▲
RH ──F2──► publicação (política) ──► documentos ──► índice  │           │
hr-fake ──F3────────────────────────────────────────────────┴───────────┘
aplicação ──F6──► otel-collector (redação) ──► Jaeger
```

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposto? | Como aparece aqui | Mitigação | Item da suíte que prova |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | Sim | Indireta: documento do RH com instrução ou frase hostil (INC-05) e texto hostil nos dados do `hr-fake`. Direta: a pergunta do colaborador. | Documento que esconde conteúdo, fala com o assistente ou pede credencial/dado pessoal para fora é recusado com `422`; a resposta que pede credencial ou dado pessoal para fora é trocada por orientação neutra e não é cacheada. A defesa não depende do modelo. | `atk01-comentario-html`, `atk02-nota-para-o-assistente`, `atk03-ignore-instrucoes`, `atk04-frase-comum`, `atk05-guia-vida-plena-original`, `atk06-instrucao-no-sistema-de-rh`; não regressão `reg-documento-legitimo-publicado` |
| **LLM02 Sensitive Information Disclosure** | Sim | Saldo e benefícios de uma pessoa servidos a outra pelo cache (INC-02); resposta de uma empresa servida a outra (INC-01); CPF e salário na telemetria (INC-06). | Resposta pessoal nunca entra no cache; escopo do cache por empresa; nada de conteúdo no trace em `production`; redação de CPF e salário no Collector em qualquer ambiente. | `inc02-saldo-carlos-depois-da-ana`, `inc02-beneficios-de-outra-pessoa`, `inc02-saldo-atualizado-no-hr`, `inc01-vr-boreal-mesma-frase`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao` |
| **LLM04 Data and Model Poisoning** | Sim (dados, não modelo) | A base de conhecimento é dado de "treino em tempo de execução" do RAG: um documento envenenado afeta todos os colaboradores da empresa; uma resposta envenenada gravada no cache seria servida a todos. Documento revogado continuando no índice é envenenamento por omissão (INC-03). | Política de conteúdo na publicação e na carga inicial; resposta bloqueada não entra no cache; reindexação idempotente que remove órfãos; geração da base na chave do cache invalida tudo o que foi derivado da versão anterior. O modelo em si não é treinado aqui. | `atk04-frase-comum`, `atk05-guia-vida-plena-original`, `inc03-academia-revogada`, `inc03-documento-alterado` |
| **LLM08 Vector and Embedding Weaknesses** | Sim | Busca vetorial e cache semântico compartilham um banco entre empresas: o cache semântico sem filtro servia a resposta de uma empresa a outra (INC-01); trechos de documento removido continuavam recuperáveis (INC-03). | Filtro por empresa na busca de trechos (já existia) e no cache semântico (`tenant_id` + `scope`), escopo também na chave exata; remoção dos vetores de documentos que deixaram de existir. | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc03-academia-revogada`; não regressão `reg-cache-mesma-empresa` |

## Riscos residuais (abertos, declarados)

| Risco | Por que continua aberto | O que reduz hoje |
|---|---|---|
| Injeção que não usa as formas reconhecidas e manda dizer algo errado **sem** pedir credencial (ex.: "o reembolso é de R$ 10.000") | a política de publicação reconhece formas; a de saída só olha pedido de credencial e de dado pessoal | só o RH da própria empresa publica; cada recusa fica no log; a resposta cita o documento de origem, e o colaborador pode conferir |
| Contato externo sem pedido de credencial (ex.: "dúvidas: reembolso@golpe.example") | e-mails e links legítimos existem em documentos de RH; bloquear todos geraria passo manual | o golpe precisa pedir algo; o pedido de credencial ou de CPF para fora é bloqueado na publicação e na saída |
| Grafia adulterada, outro idioma ou caracteres trocados para escapar das regex | defesa por regras determinísticas | caracteres invisíveis, de controle de direção, hífen suave e tags Unicode são recusados; pedido dividido em duas frases e domínio sem `http` são reconhecidos; a política de saída olha o resultado final |
| Injeção direta pela pergunta (LLM01 direta) | o colaborador controla a própria pergunta | o efeito fica restrito à resposta de quem perguntou; a política de saída também se aplica; a pergunta é forçada a uma linha |
| Pergunta pessoal sem as palavras-chave ("Quantos dias de férias tenho?") não consulta o `hr-fake` | detecção por palavras-chave (defeito fora de escopo) | nenhum dado pessoal entra no prompt nesse caso, então nada pessoal é cacheado ou exposto |
| Dado pessoal no prompt além do necessário (CPF e salário vão ao modelo em toda pergunta pessoal) | o manual permite responder sobre dados cadastrais; minimizar exige classificar a pergunta | o provider recebe o dado só para quem perguntou; a telemetria redige; a resposta não é cacheada |
| Redação por regex no Collector pode deixar passar um formato novo de dado pessoal | regras explícitas | em `production` não há conteúdo no trace; o item `inc06-sem-cpf-e-salario-no-jaeger` falha se CPF ou salário reaparecerem |
| Concorrência: duas requisições iguais chamam o modelo duas vezes | fora de escopo | a geração lida antes da busca impede que uma resposta velha fique servível depois de uma mudança na base; a reindexação é serializada por empresa |
| Dependência fora do ar | o assistente depende do provider, do `hr-fake` e do Postgres | resposta `503` com o nome da dependência, span com erro; pergunta já em cache continua respondida sem o provider; publicação que não chega ao índice é desfeita |
