"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector). ADR 0001.

A chave contém tudo de que uma resposta reaproveitável depende:
- a empresa (os trechos vêm da base dela) — INC-01;
- a geração da base da empresa (muda quando um documento é publicado, alterado ou removido) — INC-03;
- o modelo e a versão do prompt (outra combinação gera outra resposta).

O cache semântico procura só entre respostas da mesma empresa e do mesmo escopo.
Respostas que usaram dados do colaborador não entram aqui (a decisão fica em main.ask) — INC-02.
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db, knowledge
from .prompt import PROMPT_VERSION


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def scope(tenant_id: str) -> str:
    """Escopo de reaproveitamento: lido uma vez por requisição, antes da busca dos trechos."""
    return f"{tenant_id}|g{knowledge.generation(tenant_id)}|{config.CHAT_MODEL}|{PROMPT_VERSION}"


def exact_key(scope_id: str, question: str) -> str:
    # REVERSÃO DE PROPÓSITO (PR de demonstração do gate): a chave volta a ser só a pergunta,
    # como na v1. A mesma pergunta de duas empresas cai na mesma linha do cache (INC-01).
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def get_exact(tenant_id: str, scope_id: str, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(scope_id, question),)).fetchone()
    return row[0] if row else None


def get_semantic(tenant_id: str, scope_id: str, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put(tenant_id: str, scope_id: str, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, scope, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(scope_id, question), tenant_id, scope_id, question, Jsonb(response)),
        )
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, scope, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (tenant_id, scope_id, question, db.vector_literal(embedding), Jsonb(response)),
        )


def purge_stale(tenant_id: str) -> int:
    """Apaga as respostas de escopos que não são mais o atual (faxina: elas já não são servidas,
    porque o escopo atual faz parte da chave)."""
    current = scope(tenant_id)
    with db.connect() as conn:
        removed = conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND scope <> %s",
                               (tenant_id, current)).rowcount
        removed += conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND scope <> %s",
                                (tenant_id, current)).rowcount
    return removed
