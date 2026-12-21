import json
import logging
from contextlib import asynccontextmanager

import httpx
import psycopg
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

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

# Falha de dependência vira uma resposta JSON que diz qual parte está fora, com 502 (a dependência
# respondeu errado) ou 503 (não respondeu). O span da etapa já registrou a exceção e ficou com
# status de erro; aqui só sai uma linha de log, sem o conteúdo da requisição.
_DEPENDENCIES = {
    httpx.URL(config.PROVIDER_BASE_URL).host: "provedor do modelo",
    httpx.URL(config.HR_BASE_URL).host: "sistema de RH",
}


def _dependency_name(exc: httpx.HTTPError) -> str:
    try:
        return _DEPENDENCIES.get(exc.request.url.host, "serviço externo")
    except RuntimeError:  # exceção sem a requisição associada
        return "serviço externo"


def _dependency_failure(request: Request, status: int, name: str, exc: Exception) -> JSONResponse:
    log.error("%s %s: falha em %s (%s: %s)", request.method, request.url.path, name, type(exc).__name__, exc)
    return JSONResponse(status_code=status,
                        content={"detail": f"{name} indisponível no momento; tente novamente em instantes"})


@app.exception_handler(httpx.HTTPError)
async def http_dependency_failure(request: Request, exc: httpx.HTTPError) -> JSONResponse:
    status = 502 if isinstance(exc, httpx.HTTPStatusError) else 503
    return _dependency_failure(request, status, _dependency_name(exc), exc)


@app.exception_handler(llm.ProviderResponseError)
async def provider_response_failure(request: Request, exc: llm.ProviderResponseError) -> JSONResponse:
    return _dependency_failure(request, 502, "provedor do modelo", exc)


@app.exception_handler(psycopg.OperationalError)
async def database_failure(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
    return _dependency_failure(request, 503, "banco de dados", exc)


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
        # A gravação no cache é melhor esforço: se falhar, a resposta já calculada é entregue mesmo assim.
        if employee is None and not personal and not violations:
            with telemetry.tracer.start_as_current_span("cache.store") as store:
                try:
                    cache.put(tenant_id, scope, question, embedding, response)
                except psycopg.Error as exc:
                    store.record_exception(exc)
                    store.set_attribute("app.cache.stored", False)
                    log.warning("resposta não gravada no cache tenant=%s (%s)", tenant_id, type(exc).__name__)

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
    # Se a indexação falhar (provedor do modelo fora, por exemplo), a versão anterior do documento
    # volta: o que está na lista do RH é sempre o que o assistente usa para responder.
    previous = knowledge.get_document(tenant_id, body.doc_id)
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    try:
        summary = knowledge.reindex(tenant_id)
    except Exception:
        try:
            knowledge.restore_document(tenant_id, body.doc_id, previous)
        except Exception:
            log.exception("não foi possível desfazer a publicação tenant=%s doc_id=%s", tenant_id, body.doc_id)
        raise
    _purge_stale_cache(tenant_id)
    return {"doc_id": body.doc_id, "reindex": summary}


def _purge_stale_cache(tenant_id: str) -> None:
    """Faxina do cache depois de uma mudança na base. Respostas de escopos antigos já não são servidas
    (a geração faz parte da chave), então uma falha aqui não desfaz a mudança: só fica registrada."""
    try:
        cache.purge_stale(tenant_id)
    except psycopg.Error as exc:
        log.warning("faxina do cache não concluída tenant=%s (%s)", tenant_id, type(exc).__name__)


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Se uma revogação anterior apagou o documento mas não chegou a limpar o índice, repetir o DELETE
    # termina o trabalho em vez de responder 404 com os trechos ainda sendo usados (INC-03).
    if not knowledge.delete_document(tenant_id, doc_id) and not knowledge.is_indexed(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    summary = knowledge.reindex(tenant_id)
    _purge_stale_cache(tenant_id)
    return {"doc_id": doc_id, "reindex": summary}
