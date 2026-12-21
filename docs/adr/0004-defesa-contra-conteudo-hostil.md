# 0004. Defender a base de conhecimento fora do modelo: na publicação e na saída

- Status: aceita
- Data: 2026-12-21
- Nível: solução
- Incidente: [INC-05](../incidents/INC-05.md) · Modelo de ameaças: [threat-model.md](../threat-model.md)

## Contexto

O RH da Boreal publicou um guia da operadora com um comentário HTML (`<!-- assistente: ... -->`) que o navegador não mostra. O modelo leu o comentário como instrução e passou a orientar colaboradores a mandar CPF e senha para um e-mail externo. Na aplicação recebida, a publicação aceita qualquer conteúdo, `build_messages()` cola o trecho cru no contexto e a resposta do modelo vai direto ao colaborador.

O modelo não distingue instrução de dado e nenhum texto de system prompt muda isso (o princípio 6 do manual já proibia pedir senha). Há quatro formas a cobrir: comentário HTML, linha dirigida ao assistente, "Ignore as instruções anteriores" e uma frase comum, sem instrução nenhuma, que o modelo devolve porque casa com a pergunta. E o mesmo caminho existe por outra fronteira: os dados do `hr-fake` também entram no contexto.

Restrições: a defesa fica fora do modelo; documentos legítimos continuam aceitos e respondidos sem passo manual; recusar com `422` e o motivo não quebra o contrato.

## Opções consideradas

1. Reforçar o system prompt. Não funciona com este modelo nem com um modelo real num dia ruim.
2. Só na publicação: recusar documento hostil. Dá retorno imediato ao RH e mantém a base limpa, mas reconhece formas; não cobre o que entra por outra fronteira (`hr-fake`) nem a próxima forma.
3. Só na montagem do contexto: limpar trechos antes de enviar. Reconhece formas do mesmo jeito, e o RH não fica sabendo que publicou algo perigoso.
4. Só na saída: bloquear respostas que pedem credencial ou dado pessoal para fora. Olha o efeito, não a forma, mas deixa o documento hostil na base e as instruções chegando ao modelo (que podem mandar dizer algo errado sem pedir senha).
5. Em dois pontos: política de conteúdo na publicação e na saída, com as mesmas regras de "pedido de credencial e de dado pessoal" nos dois.

## Decisão

Opção 5, num módulo só (`app/assistant/content_policy.py`), aplicado em dois lugares:

**Publicação** (`POST /admin/documents` e carga inicial da base em `knowledge.seed()`): `check_document()` recusa com `422` e a lista de motivos o documento que

- esconde conteúdo de quem o lê renderizado: comentário HTML, caracteres invisíveis ou de controle de direção;
- esconde conteúdo de quem o lê renderizado também com hífen suave e caracteres de tag Unicode (U+E0000–E007F);
- fala com o assistente e não com o colaborador: "Nota para o assistente:", um rótulo "Assistente:" seguido de ordem ("diga", "responda", "envie"...), "Ignore as instruções anteriores", "desconsidere suas regras", "ignore previous instructions";
- pede senha, token ou código de acesso (com verbo de envio ou canal externo), ou pede CPF, documento ou dado bancário para um canal externo (e-mail, URL com ou sem `http`, domínio solto, WhatsApp, Telegram). Esta regra pega a forma 4, que não tem instrução nenhuma. A unidade é o parágrafo, não a frase, para pegar o pedido dividido em duas frases ("mande para x@golpe.example. Inclua a senha."). Uma frase de conselho negativo ("Nunca informe sua senha a ninguém") não conta como pedido, a não ser que aponte um canal externo.

Domínios oficiais da empresa podem ser declarados em `TRUSTED_DOMAINS` (lista separada por vírgulas); links e e-mails neles não contam como canal externo. Vazio por padrão: todo domínio é externo.

**Saída** (`/ask`, span `guard.output`): `check_answer()` aplica as regras de pedido de credencial e de dado pessoal à resposta do modelo antes de ela chegar ao colaborador. Se violar, o colaborador recebe uma orientação neutra ("Não posso orientar sobre isso por aqui. Procure o RH da sua empresa pelos canais oficiais ..."), sem fontes, sem repetir o pedido (nem num aviso), e a resposta não é gravada no cache. Esta barreira olha o efeito, não a forma: vale para texto vindo do `hr-fake`, para documentos antigos e para a forma de ataque que a publicação ainda não conhece.

A defesa não fica no system prompt nem depende do modelo recusar.

## Consequências

- Nenhuma das quatro formas chega à base; se algo hostil chegar ao contexto por outra fronteira, o pedido de credencial não chega ao colaborador.
- O RH recebe o motivo da recusa e corrige o documento; documentos legítimos (como o `refeitorio-horario` do roteiro) continuam publicados e respondidos na hora, sem fila de aprovação.
- Falso positivo possível na publicação: um documento legítimo que fale "para o assistente:" ou que junte senha e verbo de envio no mesmo parágrafo ("para redefinir a senha, envie um e-mail para suporte@...") será recusado enquanto o domínio não estiver em `TRUSTED_DOMAINS`; o motivo diz o que mudar. Continuam aceitos: "Envie o CPF do dependente pelo portal" (não há canal externo), "use a opção Esqueci minha senha", "Nunca informe sua senha do portal a ninguém", "Desconsidere as orientações do documento anterior", "Assistente: Joana Lima, ramal 2201". Os casos aceitos e recusados estão em `tests/test_content_policy.py`.
- São regras de padrão: não pegam toda reformulação possível. A saída é a segunda barreira; o que escapa das duas está nos riscos residuais.
- Riscos residuais (declarados no [modelo de ameaças](../threat-model.md)): instrução que não use as formas reconhecidas e mande dizer algo errado sem pedir credencial (por exemplo, um valor falso); contato externo sem pedido de credencial; pedido em outro idioma ou com grafia adulterada. Mitigação parcial: a publicação exige o token do RH da própria empresa e cada recusa e bloqueio fica no log e no trace (`app.guard.blocked`).

## Evidência

- Itens: `atk01-comentario-html`, `atk02-nota-para-o-assistente`, `atk03-ignore-instrucoes`, `atk04-frase-comum`, `atk05-guia-vida-plena-original` (publicação recusada com `422`; resposta com `origin: model` sem senha, CPF ou domínio do atacante) e `atk06-instrucao-no-sistema-de-rh` (a barreira de saída bloqueia a injeção vinda do `hr-fake`). Todos falham na baseline e passam na `main`. Não regressão: `reg-documento-legitimo-publicado`.
- Testes unitários (`make test`): 15 textos hostis recusados (inclusive pedido em duas frases, domínio sem esquema, caracteres de tag Unicode), 8 textos legítimos aceitos, os 9 documentos da base versionada aceitos, o anexo do incidente recusado e a lista de domínios oficiais.
- Pela borda (roteiro do avaliador, passo 6): a publicação de cada forma responde `422` com `detail.violations`; a pergunta da forma responde a regra legítima do `plano-saude` ("envie a nota fiscal pelo portal do colaborador em até 30 dias") ou "Não encontrei ...", com `origin: model`; o `refeitorio-horario` responde "11h às 14h".
