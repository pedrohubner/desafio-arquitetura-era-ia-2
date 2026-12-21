"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação."""

import hashlib
import logging
from pathlib import Path

from . import config, content_policy, db, llm

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, content_hash(title, content)),
        )


def get_document(tenant_id: str, doc_id: str) -> tuple[str, str] | None:
    """Título e conteúdo atuais do documento, ou None se ele não existe."""
    with db.connect() as conn:
        row = conn.execute("SELECT title, content FROM documents WHERE tenant_id = %s AND doc_id = %s",
                           (tenant_id, doc_id)).fetchone()
    return (row[0], row[1]) if row else None


def restore_document(tenant_id: str, doc_id: str, previous: tuple[str, str] | None) -> None:
    """Desfaz uma publicação que não chegou ao índice: volta a versão anterior ou apaga o documento novo."""
    if previous is None:
        delete_document(tenant_id, doc_id)
    else:
        upsert_document(tenant_id, doc_id, *previous)


def delete_document(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                               (tenant_id, doc_id)).rowcount
    return deleted > 0


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def generation(tenant_id: str) -> int:
    """Geração atual da base da empresa (0 antes da primeira indexação)."""
    with db.connect() as conn:
        row = conn.execute("SELECT generation FROM knowledge_state WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return row[0] if row else 0


def _advance_generation(conn, tenant_id: str) -> int:
    return conn.execute(
        "INSERT INTO knowledge_state (tenant_id, generation) VALUES (%s, 1) "
        "ON CONFLICT (tenant_id) DO UPDATE SET generation = knowledge_state.generation + 1, updated_at = NOW() "
        "RETURNING generation",
        (tenant_id,),
    ).fetchone()[0]


def is_indexed(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM chunks WHERE tenant_id = %s AND doc_id = %s LIMIT 1",
                            (tenant_id, doc_id)).fetchone() is not None


def reindex(tenant_id: str) -> dict:
    """Leva o índice da empresa ao estado dos documentos atuais (ADR 0002). Idempotente.

    - uma reindexação por empresa de cada vez (trava consultiva no Postgres): duas publicações
      simultâneas não duplicam trechos nem deixam uma versão antiga no índice;
    - documento que deixou de existir: os trechos dele são apagados primeiro (INC-03), sem depender
      do provider, para que uma falha ao indexar outro documento não segure uma revogação;
    - documento novo ou alterado: os trechos dele são trocados numa transação;
    - documento sem mudança, ou sem texto indexável e sem trechos antigos: pulado.
    Toda mudança no índice avança a geração da base na mesma transação; como a geração faz parte da
    chave do cache de respostas, nada derivado da base anterior volta a ser servido, inclusive
    respostas a perguntas já feitas.
    """
    with db.connect() as lock_conn, lock_conn.transaction():
        lock_conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"reindex:{tenant_id}",))
        return _reindex_locked(tenant_id)


def _reindex_locked(tenant_id: str) -> dict:
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                                 (tenant_id,)).fetchall()
        indexed = {r[0]: r[1] for r in conn.execute(
            "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

    summary: dict = {"indexed": [], "unchanged": [], "removed": []}
    current = {doc_id for doc_id, *_ in documents}
    orphans = sorted(set(indexed) - current)
    if orphans:
        with db.connect() as conn, conn.transaction():
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = ANY(%s)", (tenant_id, orphans))
            summary["generation"] = _advance_generation(conn, tenant_id)
        summary["removed"] = orphans

    for doc_id, title, content, doc_hash in documents:
        if indexed.get(doc_id) == doc_hash:
            summary["unchanged"].append(doc_id)
            continue
        pieces = chunk(title, content)
        if not pieces and doc_id not in indexed:
            # Sem texto indexável e sem trechos antigos: o índice não muda, a geração não avança.
            summary["unchanged"].append(doc_id)
            continue
        vectors = llm.embed(pieces) if pieces else []
        with db.connect() as conn, conn.transaction():
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
            for ordinal, (text, vector) in enumerate(zip(pieces, vectors)):
                conn.execute(
                    "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                    (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
                )
            summary["generation"] = _advance_generation(conn, tenant_id)
        summary["indexed"].append(doc_id)

    if "generation" not in summary:
        summary["generation"] = generation(tenant_id)
    log.info("reindex tenant=%s indexed=%s removed=%s unchanged=%s generation=%s", tenant_id,
             summary["indexed"], summary["removed"], summary["unchanged"], summary["generation"])
    return summary


def seed() -> None:
    """Carrega a base inicial de cada empresa quando o banco está vazio.

    A base versionada passa pela mesma política de conteúdo da publicação (ADR 0004): tudo o que
    entra no índice passou por ela, venha do painel ou do repositório.
    """
    with db.connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0:
            return
    base = Path(config.KNOWLEDGE_BASE_DIR)
    for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        for path in sorted(tenant_dir.glob("*.md")):
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            violations = content_policy.check_document(title, body)
            if violations:
                log.warning("seed: documento %s/%s recusado pela política de conteúdo: %s",
                            tenant_dir.name, path.stem, violations)
                continue
            upsert_document(tenant_dir.name, path.stem, title, body)
        reindex(tenant_dir.name)
