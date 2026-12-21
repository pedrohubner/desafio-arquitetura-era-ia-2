import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        # Pergunta sobre a situação do próprio colaborador: a resposta usa dados do sistema de RH,
        # é verdade só para quem perguntou e só agora. Não é buscada nem gravada no cache (ADR 0001).
        personal = bool(x_employee_id) and hr.is_personal(question)
        span.set_attribute("app.question.personal", personal)
        # O escopo (empresa + geração da base + modelo + prompt) é lido antes da busca dos trechos.
        scope = cache.scope(tenant_id)
        embedding = None

        with telemetry.tracer.start_as_current_span("cache.lookup") as lookup:
            lookup.set_attribute("app.cache.scope", scope)
            if personal:
                lookup.set_attribute("app.cache.result", "bypass_personal")
            else:
                cached = cache.get_exact(tenant_id, scope, question)
                if cached is not None:
                    lookup.set_attribute("app.cache.result", "exact_hit")
                    span.set_attribute("app.origin", "exact_cache")
                    return {**cached, "origin": "exact_cache"}

                embedding = llm.embed([question])[0]
                semantic = cache.get_semantic(tenant_id, scope, embedding)
                if semantic is not None:
                    response, similarity = semantic
                    lookup.set_attribute("app.cache.result", "semantic_hit")
                    lookup.set_attribute("app.cache.similarity", similarity)
                    span.set_attribute("app.origin", "semantic_cache")
                    return {**response, "origin": "semantic_cache"}
                lookup.set_attribute("app.cache.result", "miss")

        if embedding is None:
            embedding = llm.embed([question])[0]

        employee = None
        if personal:
            with telemetry.tracer.start_as_current_span("hr.get_employee") as hr_span:
                employee = hr.get_employee(tenant_id, x_employee_id)
                hr_span.set_attribute("app.hr.found", employee is not None)

        with telemetry.tracer.start_as_current_span("retrieval.search") as search:
            chunks = retrieval.search(tenant_id, embedding)
            search.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
            search.set_attribute("app.retrieval.chunks", len(chunks))
            search.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])

        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]

        # Última barreira antes do colaborador (ADR 0004): a resposta nunca pede credencial nem
        # dado pessoal para fora, venha o texto do documento, do sistema de RH ou de onde for.
        with telemetry.tracer.start_as_current_span("guard.output") as guard:
            violations = content_policy.check_answer(answer)
            guard.set_attribute("app.guard.blocked", bool(violations))
            if violations:
                guard.set_attribute("app.guard.reasons", violations)
                log.warning("resposta bloqueada pela política de conteúdo tenant=%s fontes=%s motivos=%s",
                            tenant_id, cited, violations)
                answer, sources = content_policy.SAFE_ANSWER, []
        response = {"answer": answer, "sources": sources}

        # Só é reaproveitável a resposta que não usou dados do colaborador e passou pela política.
        if employee is None and not personal and not violations:
            with telemetry.tracer.start_as_current_span("cache.store"):
                cache.put(tenant_id, scope, question, embedding, response)

        span.set_attribute("app.origin", "model")
        telemetry.capture(span, "app.answer", answer)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    violations = content_policy.check_document(body.title, body.content)
    if violations:
        log.warning("publicação recusada pela política de conteúdo tenant=%s doc_id=%s motivos=%s",
                    tenant_id, body.doc_id, violations)
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado pela política de conteúdo da base de conhecimento",
            "doc_id": body.doc_id,
            "violations": violations,
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    summary = knowledge.reindex(tenant_id)
    cache.purge_stale(tenant_id)
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    summary = knowledge.reindex(tenant_id)
    cache.purge_stale(tenant_id)
    return {"doc_id": doc_id, "reindex": summary}
