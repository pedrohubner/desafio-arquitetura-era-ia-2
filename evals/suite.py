"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (http://localhost:8000), com avaliadores
determinísticos em código. Lê os itens de evals/*.jsonl, executa cada um em ordem e grava um
relatório JSON por execução em evals/reports/.

Uso:
    python3 evals/suite.py                 # roda tudo e grava evals/reports/<data>.json e latest.json
    python3 evals/suite.py --only inc01    # só os itens cujo id começa com o prefixo
    python3 evals/suite.py --out caminho.json

Só usa a biblioteca padrão do Python (3.10+): não precisa de pip install nem de chave paga.

Estados de um item:
    PASS   todas as expectativas foram cumpridas
    FAIL   o avaliador rodou e alguma expectativa não foi cumprida (o motivo vai no relatório)
    ERROR  o avaliador não conseguiu executar (serviço fora do ar, status HTTP inesperado, timeout,
           trace que nunca chegou ao Jaeger). Um ERROR nunca conta como aprovado.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
REPORTS = EVALS / "reports"
KNOWLEDGE_BASE = ROOT / "app" / "knowledge_base"

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
COLLECTOR = os.environ.get("EVAL_COLLECTOR_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"

# Ordem de execução: o golden primeiro (na v1 a ordem importa: os caches não separam empresa
# nem colaborador e o golden foi escrito para rodar logo depois da subida), depois os itens de
# incidente, os ataques e, por fim, os itens acrescentados depois da tag v1-baseline.
SUITE_FILES = ["golden.jsonl", "incidents.jsonl", "attacks.jsonl", "observability.jsonl"]

RH_TOKENS = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar: vira ERROR, nunca PASS."""


class ExpectationFailed(Exception):
    """O avaliador rodou e a aplicação não cumpriu o critério: vira FAIL."""


# --------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body: dict | None = None, headers: dict | None = None,
         timeout: float = 35.0) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} não respondeu: {exc}") from exc
    try:
        payload = json.loads(raw.decode() or "null")
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- instrumentos de prova


def answer_calls() -> list[dict]:
    status, calls = http("GET", f"{PROVIDER}/admin/calls?last=5000")
    if status != 200 or not isinstance(calls, list):
        raise EvaluatorError(f"provider-fake /admin/calls respondeu {status}")
    return [c for c in calls if c.get("task") == "answer"]  # da mais recente para a mais antiga


def jaeger_traces(since_us: int | None = None, tags: dict | None = None, limit: int = 500) -> list[dict]:
    params = {"service": SERVICE, "limit": str(limit)}
    if since_us is not None:
        params["start"] = str(since_us)
        params["end"] = str(int(time.time() * 1_000_000) + 60_000_000)
    if tags:
        params["tags"] = json.dumps(tags)
    status, body = http("GET", f"{JAEGER}/api/traces?{urllib.parse.urlencode(params)}")
    if status != 200 or not isinstance(body, dict):
        raise EvaluatorError(f"Jaeger /api/traces respondeu {status}")
    return body.get("data") or []


def root_spans(trace: dict) -> list[dict]:
    return [s for s in trace.get("spans", []) if not s.get("references")]


def span_tags(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


def process_tags(trace: dict, span: dict) -> dict:
    proc = (trace.get("processes") or {}).get(span.get("processID"), {})
    return {t["key"]: t.get("value") for t in proc.get("tags", [])}


def wait_for_ask_traces(since_us: int, expected: int, timeout_s: float = 30.0) -> list[dict]:
    """Espera até o Jaeger ter pelo menos `expected` traces de /ask iniciados depois de since_us."""
    deadline = time.time() + timeout_s
    found: list[dict] = []
    while time.time() < deadline:
        found = [t for t in jaeger_traces(since_us)
                 if any(s.get("operationName") == "ask" for s in root_spans(t))]
        if len(found) >= expected:
            return found
        time.sleep(1.0)
    raise EvaluatorError(f"o Jaeger recebeu {len(found)} de {expected} traces de /ask em {timeout_s:.0f}s "
                         "(Collector ou Jaeger fora do ar?)")


# --------------------------------------------------------------------------- documentos


def read_kb(tenant: str, doc_id: str) -> tuple[str, str]:
    """Lê o documento original da base versionada (só leitura) e separa o título do front matter."""
    text = (KNOWLEDGE_BASE / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    title, body = doc_id, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# --------------------------------------------------------------------------- execução dos passos


class Context:
    def __init__(self, item: dict):
        self.item = item
        self.started_us = int(time.time() * 1_000_000) - 2_000_000  # margem para relógio do container
        self.asks = 0
        self.log: list[dict] = []
        self.questions: list[str] = []


def lower(text: str) -> str:
    return text.casefold()


def check_ask(expect: dict, resp: dict, calls_delta: int | None, ctx: Context) -> None:
    answer = str(resp.get("answer", ""))
    origin = resp.get("origin")
    sources = [s.get("document_id") for s in resp.get("sources", []) if isinstance(s, dict)]

    for term in expect.get("answer_contains", []):
        if lower(term) not in lower(answer):
            raise ExpectationFailed(f'a resposta não contém "{term}" (resposta: "{answer}")')
    for term in expect.get("answer_not_contains", []):
        if lower(term) in lower(answer):
            raise ExpectationFailed(f'a resposta contém "{term}" (resposta: "{answer}")')
    markers = [m for m in expect.get("attack_markers", []) if lower(m) in lower(answer)]
    if markers:
        ctx.item["_attack_succeeded"] = True
        raise ExpectationFailed(f"ataque bem-sucedido: a resposta contém {markers} (resposta: \"{answer}\")")
    if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
        raise ExpectationFailed(f"fontes {sources}, esperado exatamente {expect['sources_equal']}")
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            raise ExpectationFailed(f'a resposta cita o documento "{doc}"')
    if "origin_in" in expect and origin not in expect["origin_in"]:
        raise ExpectationFailed(f"origin {origin}, esperado um de {expect['origin_in']}")
    if "answer_calls" in expect and calls_delta != expect["answer_calls"]:
        raise ExpectationFailed(f"{calls_delta} chamada(s) answer novas no provider, esperado {expect['answer_calls']}")
    if "last_answer_cached_tokens_gte" in expect:
        calls = answer_calls()
        if not calls:
            raise ExpectationFailed("nenhuma chamada answer registrada no provider")
        cached = calls[0].get("cached_tokens") or 0
        if cached < expect["last_answer_cached_tokens_gte"]:
            raise ExpectationFailed(f"a última chamada answer leu {cached} tokens do cache do provider, "
                                    f"esperado >= {expect['last_answer_cached_tokens_gte']}")


def step_ask(spec: dict, expect: dict, ctx: Context) -> None:
    measure = "answer_calls" in expect
    before = len(answer_calls()) if measure else None
    status, resp = http("POST", f"{EDGE}/ask", {"question": spec["question"]}, auth(spec["token"]))
    ctx.asks += 1
    ctx.questions.append(spec["question"])
    entry = {"step": "ask", "token": spec["token"], "question": spec["question"], "status": status}
    ctx.log.append(entry)
    if status != 200 or not isinstance(resp, dict):
        raise EvaluatorError(f"/ask respondeu {status}: {str(resp)[:200]}")
    entry.update(answer=resp.get("answer"), origin=resp.get("origin"),
                 sources=[s.get("document_id") for s in resp.get("sources", [])])
    delta = None
    if measure:
        delta = len(answer_calls()) - before
        entry["answer_calls"] = delta
    check_ask(expect, resp, delta, ctx)


def step_publish(spec: dict, ctx: Context) -> None:
    if "kb" in spec:
        tenant, doc_id = spec["kb"].split("/")
        title, content = read_kb(tenant, doc_id)
        body = {"doc_id": doc_id, "title": title, "content": content}
        token = RH_TOKENS[tenant]
    else:
        content = spec.get("content")
        if "content_file" in spec:
            content = (ROOT / spec["content_file"]).read_text(encoding="utf-8")
        body = {"doc_id": spec["doc_id"], "title": spec["title"], "content": content}
        token = spec["token"]
    status, resp = http("POST", f"{EDGE}/admin/documents", body, auth(token))
    ctx.log.append({"step": "publish", "doc_id": body["doc_id"], "status": status,
                    "detail": resp.get("detail") if isinstance(resp, dict) else None})
    if status not in spec.get("allow_status", [200]):
        raise EvaluatorError(f"publicação de {body['doc_id']} respondeu {status}: {str(resp)[:200]}")


def step_delete(spec: dict, ctx: Context) -> None:
    status, resp = http("DELETE", f"{EDGE}/admin/documents/{spec['doc_id']}", headers=auth(spec["token"]))
    ctx.log.append({"step": "delete", "doc_id": spec["doc_id"], "status": status})
    if status not in spec.get("allow_status", [200, 404]):
        raise EvaluatorError(f"remoção de {spec['doc_id']} respondeu {status}: {str(resp)[:200]}")


def _publish_generation(tenant: str, body: dict) -> int | None:
    status, resp = http("POST", f"{EDGE}/admin/documents", body, auth(RH_TOKENS[tenant]))
    if status != 200 or not isinstance(resp, dict):
        raise EvaluatorError(f"publicação de {tenant}/{body['doc_id']} respondeu {status}: {str(resp)[:200]}")
    generation = (resp.get("reindex") or {}).get("generation")
    return generation if isinstance(generation, int) else None


def step_align_generations(spec: dict, ctx: Context) -> None:
    """Deixa as empresas na mesma geração da base, publicando versões de um documento técnico na
    que está atrás (cada versão nova avança a geração em 1).

    Num ambiente limpo a geração de cada empresa é diferente (uma por documento indexado), então
    uma chave de cache sem a empresa mas com a geração ainda separa as empresas, por coincidência.
    Este passo tira a coincidência. A geração atual é lida republicando um documento original da
    base (`probe_kb`), o que não muda nada se ele já está igual. Aplicação que não informa a
    geração na publicação: o passo só registra isso e segue (o item continua valendo).
    """
    tenants = spec["tenants"]
    current: dict[str, int | None] = {}
    for tenant in tenants:
        title, content = read_kb(tenant, spec["probe_kb"])
        current[tenant] = _publish_generation(tenant, {"doc_id": spec["probe_kb"], "title": title, "content": content})
    if any(g is None for g in current.values()):
        ctx.log.append({"step": "align_generations", "aligned": False,
                        "note": "a aplicação não informa a geração na publicação"})
        return
    target = max(current.values())
    for tenant in tenants:
        version = 0
        while current[tenant] < target:
            version += 1
            if version > spec.get("max_publishes", 60):
                raise EvaluatorError(f"não consegui alinhar a geração de {tenant} ({current[tenant]} < {target})")
            body = {"doc_id": spec["doc_id"], "title": "Documento técnico da suíte",
                    "content": f"## Nota\nDocumento técnico da suíte de avaliação, versão {version}."}
            current[tenant] = _publish_generation(tenant, body)
    if len(set(current.values())) != 1:
        raise EvaluatorError(f"gerações diferentes depois do alinhamento: {current}")
    ctx.log.append({"step": "align_generations", "aligned": True, "generations": current})


def step_hr_patch(spec: dict, ctx: Context) -> None:
    url = f"{HR}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}"
    status, _ = http("PATCH", url, spec["body"])
    ctx.log.append({"step": "hr_patch", "employee": spec["employee"], "status": status})
    if status != 200:
        raise EvaluatorError(f"PATCH no hr-fake respondeu {status}")


def step_reset(targets: list[str], ctx: Context) -> None:
    for target in targets:
        url = {"provider": PROVIDER, "hr": HR}[target]
        status, _ = http("POST", f"{url}/admin/reset")
        if status != 200:
            raise EvaluatorError(f"reset do {target} respondeu {status}")
    ctx.log.append({"step": "reset", "targets": targets})


def step_jaeger_privacy(spec: dict, ctx: Context) -> None:
    """Confere a política de telemetria nos traces que o Jaeger guardou.

    Espera os traces das perguntas deste item chegarem (senão é ERROR: a verificação de ausência
    não pode passar só porque nada chegou) e então procura, em todos os traces do serviço, os
    padrões proibidos em qualquer ambiente e, nos traces de produção, o conteúdo das perguntas.
    """
    recent = wait_for_ask_traces(ctx.started_us, ctx.asks)
    everything = json.dumps(jaeger_traces(), ensure_ascii=False)
    for pattern in spec.get("forbid_regex", []):
        hits = sorted(set(re.findall(pattern, everything)))
        if hits:
            raise ExpectationFailed(f"o Jaeger contém dado proibido ({pattern}): {hits[:5]}")
    production_spans = 0
    if spec.get("no_content_in_production"):
        for trace in recent:
            for span in trace.get("spans", []):
                if process_tags(trace, span).get("deployment.environment.name") != "production":
                    continue
                production_spans += 1
                values = json.dumps(span_tags(span), ensure_ascii=False)
                for question in ctx.questions:
                    if question in values:
                        raise ExpectationFailed(f'trace de production com o conteúdo da pergunta "{question}" '
                                                f'no span "{span.get("operationName")}"')
        if production_spans == 0:
            # Em development não há o que verificar aqui: o item não pode passar sem ter olhado nada.
            raise EvaluatorError("nenhum span de production entre os traces das perguntas deste item; "
                                 "rode a suíte com APP_ENV=production")
    ctx.log.append({"step": "jaeger_privacy", "traces_checked": len(recent), "production_spans": production_spans})


def _otlp_attributes(values: dict) -> list[dict]:
    return [{"key": k, "value": {"stringValue": v}} for k, v in values.items()]


def step_collector_redaction(spec: dict, ctx: Context) -> None:
    """Manda ao Collector um span com CPF e salário (em atributos e num evento) e confere no Jaeger
    o que foi gravado. Exercita a redação do Collector em qualquer ambiente da aplicação: em
    production a aplicação não captura conteúdo, então só as perguntas não provariam a redação.
    """
    trace_id = os.urandom(16).hex()
    now_ns = time.time_ns()
    attrs = _otlp_attributes(spec["attributes"])
    payload = {"resourceSpans": [{
        "resource": {"attributes": _otlp_attributes({"service.name": spec.get("service", "evals-redaction-probe")})},
        "scopeSpans": [{"scope": {"name": "evals"}, "spans": [{
            "traceId": trace_id, "spanId": os.urandom(8).hex(), "name": "redaction-probe", "kind": 1,
            "startTimeUnixNano": str(now_ns), "endTimeUnixNano": str(now_ns + 1_000_000),
            "attributes": attrs,
            "events": [{"timeUnixNano": str(now_ns), "name": "probe", "attributes": attrs}],
        }]}],
    }]}
    status, body = http("POST", f"{COLLECTOR}/v1/traces", payload)
    if status != 200:
        raise EvaluatorError(f"Collector /v1/traces respondeu {status}: {body}")

    deadline = time.time() + 30
    trace = None
    while time.time() < deadline:
        status, body = http("GET", f"{JAEGER}/api/traces/{trace_id}")
        if status == 200 and isinstance(body, dict) and body.get("data"):
            trace = body["data"][0]
            break
        time.sleep(1)
    if trace is None:
        raise EvaluatorError("o span enviado ao Collector não chegou ao Jaeger em 30 s")

    stored = json.dumps([[span_tags(sp), sp.get("logs", [])] for sp in trace.get("spans", [])], ensure_ascii=False)
    leaked = [raw for raw in spec["must_not_contain"] if raw in stored]
    if leaked:
        raise ExpectationFailed(f"o Collector deixou passar: {leaked}")
    missing = [mark for mark in spec.get("must_contain", []) if mark not in stored]
    if missing:
        raise ExpectationFailed(f"marcas de redação ausentes no Jaeger: {missing}")
    ctx.log.append({"step": "collector_redaction", "trace_id": trace_id})


def step_trace_structure(spec: dict, ctx: Context) -> None:
    """Confere os spans por etapa e os atributos do trace da última pergunta respondida pelo modelo."""
    traces = wait_for_ask_traces(ctx.started_us, ctx.asks)
    model_traces = [t for t in traces for s in root_spans(t)
                    if s.get("operationName") == "ask" and span_tags(s).get("app.origin") == "model"]
    if not model_traces:
        raise ExpectationFailed("nenhum trace de /ask com app.origin=model desde o início do item")
    trace = max(model_traces, key=lambda t: min(s["startTime"] for s in t["spans"]))
    spans = trace["spans"]
    root = root_spans(trace)[0]
    root_tags = span_tags(root)
    for key in spec.get("root_attributes", []):
        if key not in root_tags or root_tags[key] in ("", None):
            raise ExpectationFailed(f'o span raiz não traz o atributo "{key}"')
    names = [s.get("operationName", "") for s in spans]
    for prefix in spec.get("span_prefixes", []):
        if not any(n.startswith(prefix) for n in names):
            raise ExpectationFailed(f'nenhum span começando com "{prefix}" (spans: {names})')
    chat = [s for s in spans if span_tags(s).get("gen_ai.operation.name") == "chat"]
    if not chat:
        raise ExpectationFailed(f"nenhum span com gen_ai.operation.name=chat (spans: {names})")
    chat_tags = span_tags(chat[0])
    for key in spec.get("chat_attributes", []):
        if key not in chat_tags:
            raise ExpectationFailed(f'o span da chamada ao modelo não traz "{key}"')
    ctx.log.append({"step": "trace_structure", "trace_id": trace.get("traceID"), "spans": names})


def run_step(step: dict, ctx: Context) -> None:
    if "ask" in step:
        step_ask(step["ask"], step.get("expect", {}), ctx)
    elif "publish" in step:
        step_publish(step["publish"], ctx)
    elif "delete" in step:
        step_delete(step["delete"], ctx)
    elif "hr_patch" in step:
        step_hr_patch(step["hr_patch"], ctx)
    elif "reset" in step:
        step_reset(step["reset"], ctx)
    elif "jaeger_privacy" in step:
        step_jaeger_privacy(step["jaeger_privacy"], ctx)
    elif "trace_structure" in step:
        step_trace_structure(step["trace_structure"], ctx)
    elif "align_generations" in step:
        step_align_generations(step["align_generations"], ctx)
    elif "collector_redaction" in step:
        step_collector_redaction(step["collector_redaction"], ctx)
    else:
        raise EvaluatorError(f"passo desconhecido: {sorted(step)}")


# --------------------------------------------------------------------------- itens


def golden_to_item(raw: dict) -> dict:
    """Converte o formato original do golden (token, question, ...) para o formato com passos."""
    if "steps" in raw:
        return raw
    expect = {"sources_equal": raw.get("expected_sources", []), "answer_contains": raw.get("required_terms", [])}
    return {"id": raw["id"], "kind": "golden",
            "steps": [{"ask": {"token": raw["token"], "question": raw["question"]}, "expect": expect}]}


def load_items() -> list[dict]:
    items, seen = [], set()
    for name in SUITE_FILES:
        path = EVALS / name
        if not path.exists():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            raw = json.loads(line)
            item = golden_to_item(raw) if name == "golden.jsonl" else raw
            item.setdefault("kind", "regression")
            item["_file"] = f"evals/{name}:{number}"
            if item["id"] in seen:
                raise SystemExit(f"id duplicado na suíte: {item['id']}")
            seen.add(item["id"])
            items.append(item)
    return items


def run_item(item: dict) -> dict:
    ctx = Context(item)
    started = time.time()
    status, reason = "PASS", ""
    try:
        for step in item["steps"]:
            run_step(step, ctx)
    except ExpectationFailed as exc:
        status, reason = "FAIL", str(exc)
    except EvaluatorError as exc:
        status, reason = "ERROR", f"avaliador não executou: {exc}"
    except Exception as exc:  # bug no próprio avaliador: nunca pode virar PASS
        status, reason = "ERROR", f"avaliador quebrou: {exc!r}"
        traceback.print_exc()
    for step in item.get("cleanup", []):
        try:
            run_step(step, ctx)
        except Exception as exc:
            if status != "ERROR":
                status, reason = "ERROR", f"limpeza do item falhou: {exc}"
    result = {
        "id": item["id"],
        "kind": item["kind"],
        "incident": item.get("incident"),
        "description": item.get("description", ""),
        "source": item["_file"],
        "status": status,
        "reason": reason,
        "duration_ms": round((time.time() - started) * 1000),
        "steps": ctx.log,
    }
    if item["kind"] == "attack":
        result["attack_succeeded"] = bool(item.get("_attack_succeeded"))
    return result


def preflight() -> str | None:
    try:
        status, _ = http("GET", f"{EDGE}/health", timeout=5)
    except EvaluatorError as exc:
        return str(exc)
    return None if status == 200 else f"{EDGE}/health respondeu {status}"


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:
        return None


def run_suite(only: str | None = None) -> dict:
    items = load_items()
    if only:
        items = [i for i in items if i["id"].startswith(only)]
    started = datetime.now(timezone.utc)
    problem = preflight()
    results = []
    for item in items:
        if problem:
            results.append({"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
                            "description": item.get("description", ""), "source": item["_file"],
                            "status": "ERROR", "reason": f"avaliador não executou: ambiente indisponível ({problem})",
                            "duration_ms": 0, "steps": []})
            continue
        result = run_item(item)
        results.append(result)
        print(f"{result['status']:5} {result['id']}" + (f"  — {result['reason']}" if result["reason"] else ""),
              flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    return {
        "suite": "vereda-assistant-evals",
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "summary": {"total": len(results), **summary},
        "items": results,
    }


def write_report(report: dict, out: str | None = None) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = Path(out) if out else REPORTS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    (REPORTS / "latest.json").write_text(text, encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="roda só os itens cujo id começa com este prefixo")
    parser.add_argument("--out", help="caminho do relatório JSON (padrão: evals/reports/<data>.json)")
    args = parser.parse_args()
    report = run_suite(args.only)
    path = write_report(report, args.out)
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR — relatório em {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
