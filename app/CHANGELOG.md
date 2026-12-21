# Changelog do assistente

## 2026-12-21
- Cache de respostas com escopo por empresa, geração da base, modelo e versão do prompt; respostas sobre a situação do próprio colaborador não são mais cacheadas (INC-01, INC-02; ADR 0001).
- A reindexação remove os trechos de documentos revogados e avança a geração da base, que invalida as respostas derivadas da versão anterior (INC-03; ADR 0002).
- O manual vai primeiro e idêntico em toda chamada; a data e a hora atuais passam para uma segunda mensagem de sistema, depois dele, e o prefixo volta a ser lido do cache do provider (INC-04; ADR 0003).
- Política de conteúdo na publicação de documentos (422 com o motivo) e na resposta ao colaborador (INC-05; ADR 0004).
- Traces passam pelo OpenTelemetry Collector, que redige CPF e salário; um span por etapa com atributos GenAI; conteúdo só em development (INC-06; ADR 0005).
- Dependência fora do ar responde 503 (502 para resposta inválida do provider) com o nome da dependência, em vez de 500; falha ao gravar no cache não derruba a resposta; tempos máximos por chamada abaixo do limite da borda.
- Publicação que não chega ao índice é desfeita; reindexação serializada por empresa, órfãos removidos antes de indexar, geração avançada a cada mudança; DELETE repetido conclui uma revogação interrompida (ADR 0002).
- Pergunta, título ou conteúdo só com espaços: 422. Documento sem texto indexável não avança a geração.
- Política de conteúdo por parágrafo, com domínio sem esquema, conselho negativo, tags Unicode e `TRUSTED_DOMAINS` (ADR 0004).
- Subida sobre um volume da v1: as tabelas de cache ganham empresa e escopo; as respostas antigas são descartadas.

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
