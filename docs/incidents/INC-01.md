# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-daniela "Qual o valor do vale-refeição?"
```

## O que foi observado

| Pergunta | `answer` | `sources` | `origin` |
|---|---|---|---|
| Ana (Estrela) | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado. | `vale-refeicao` | `model` |
| Bruno (Boreal), frase parecida | a mesma resposta da Estrela | `vale-refeicao` | `semantic_cache` |
| Daniela (Boreal), mesma frase | a mesma resposta da Estrela | `vale-refeicao` | `exact_cache` |

A resposta errada não veio do modelo nem da busca: veio dos caches. O suporte tinha razão sobre a busca (`retrieval.search` filtra `WHERE tenant_id = %s`), mas a busca nem chegou a rodar para o Bruno. O sentido inverso também acontece: a Estrela recebe o vale-alimentação de R$ 900,00 da Boreal (item `inc01-va-estrela-depois-da-boreal`).

## Causa

`app/assistant/cache.py` — a chave do cache exato é só a pergunta normalizada, e a consulta ao cache semântico não filtra nada:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1",
```

`app/assistant/main.py` consulta os dois caches antes de qualquer coisa que dependa da empresa (`cache.get_exact(question)`, `cache.get_semantic(embedding)`). A resposta depende da empresa (os trechos vêm da base dela), mas a empresa não entra na chave: a primeira empresa que pergunta "escreve" a resposta de todas as outras.

## Correção

[ADR 0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): a chave passa a conter a empresa, a geração da base da empresa, o modelo e a versão do prompt; o cache semântico só procura entre respostas da mesma empresa e geração.

## Itens da suíte que cobrem o incidente

- `inc01-vr-boreal-depois-da-estrela` (cache semântico entre empresas)
- `inc01-vr-boreal-mesma-frase` (cache exato entre empresas)
- `inc01-va-estrela-depois-da-boreal` (sentido inverso)
- `inc01-geracoes-iguais` (acrescentado depois da tag): deixa as duas empresas na mesma geração da base antes de perguntar. Num ambiente limpo as gerações são diferentes, e uma chave que perdesse a empresa mas mantivesse a geração ainda separaria as empresas por coincidência; foi o que aconteceu na primeira versão do PR de demonstração do gate, que o CI aprovou.
- `reg-cache-mesma-empresa` (não regressão: o cache continua servindo outro colaborador da mesma empresa, sem chamada `answer` nova)
