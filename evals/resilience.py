"""Cenários de falha, concorrência e migração, contra o ambiente do compose (make resilience).

Fica fora do gate: para e religa contêineres (provider-fake, hr-fake, postgres) e mexe no banco.
Rode num ambiente que pode ser descartado; ao final, `make fresh` volta ao estado limpo.

Cada cenário verifica o efeito esperado e imprime OK ou FALHOU; o código de saída é 1 se algum falhar.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite import EDGE, ROOT, auth, http  # noqa: E402

RH = auth("tok-rh-boreal")
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'OK     ' if ok else 'FALHOU '} {name}" + (f"  ({detail})" if detail and not ok else ""))


def compose(*args: str) -> str:
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def psql(sql: str) -> str:
    return compose("exec", "-T", "postgres", "psql", "-U", "vereda", "-d", "vereda", "-tAc", sql).strip()


def wait_healthy(timeout_s: float = 60) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if http("GET", f"{EDGE}/health", timeout=3)[0] == 200:
                return
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("a aplicação não voltou a responder /health")


def ask(token: str, question: str) -> tuple[int, object]:
    return http("POST", f"{EDGE}/ask", {"question": question}, auth(token))


def publish(doc_id: str, content: str, title: str = "Teste") -> tuple[int, object]:
    return http("POST", f"{EDGE}/admin/documents", {"doc_id": doc_id, "title": title, "content": content}, RH)


def delete(doc_id: str) -> tuple[int, object]:
    return http("DELETE", f"{EDGE}/admin/documents/{doc_id}", headers=RH)


def listed(doc_id: str) -> bool:
    status, docs = http("GET", f"{EDGE}/admin/documents", headers=RH)
    return status == 200 and any(d["doc_id"] == doc_id for d in docs)


def detail(body: object) -> str:
    return body.get("detail", "") if isinstance(body, dict) else str(body)


class stopped:
    """Para um serviço do compose no bloco e religa ao sair, mesmo com erro."""

    def __init__(self, service: str):
        self.service = service

    def __enter__(self):
        compose("stop", self.service)

    def __exit__(self, *exc):
        compose("start", self.service)
        time.sleep(2)
        wait_healthy()


def provider_down() -> None:
    publish("teste-resiliencia", "## Regra\nO estacionamento abre às 7h.")
    ask("tok-bruno", "Que horas abre o estacionamento?")  # fica no cache exato
    with stopped("provider-fake"):
        status, body = ask("tok-bruno", "Que horas abre o estacionamento?")
        check("provider fora: pergunta já em cache continua respondida", status == 200, f"{status}")
        status, body = ask("tok-bruno", "Qual a cor do crachá dos visitantes?")
        check("provider fora: pergunta nova -> 503 com a dependência",
              status == 503 and "provedor do modelo" in detail(body), f"{status} {body}")
        status, _ = publish("teste-resiliencia", "## Regra\nO estacionamento abre às 9h.")
        check("provider fora: atualização recusada com 503", status == 503, f"{status}")
        status, _ = publish("teste-resiliencia-novo", "## Regra\nO bicicletário fica no subsolo.")
        check("provider fora: documento novo não fica na lista", status == 503 and not listed("teste-resiliencia-novo"))
        status, body = delete("teste-resiliencia")
        check("provider fora: revogação funciona (não depende do provider)", status == 200, f"{status} {body}")
    status, body = ask("tok-bruno", "Que horas abre o estacionamento?")
    check("provider de volta: documento revogado não é mais usado",
          status == 200 and "7h" not in body["answer"], f"{status} {body}")


def hr_down() -> None:
    with stopped("hr-fake"):
        status, body = ask("tok-bruno", "Quantos dias de férias eu tenho?")
        check("hr fora: pergunta pessoal -> 503 com a dependência",
              status == 503 and "sistema de RH" in detail(body), f"{status} {body}")
        status, _ = ask("tok-bruno", "Quantos dias de férias coletivas a empresa dá?")
        check("hr fora: pergunta geral continua respondida", status == 200, f"{status}")


def database_down() -> None:
    with stopped("postgres"):
        status, body = ask("tok-bruno", "Qual o horário do refeitório?")
        check("banco fora: pergunta -> 503 com a dependência",
              status == 503 and "banco de dados" in detail(body), f"{status} {body}")
    status, _ = ask("tok-bruno", "Qual o horário do refeitório?")
    check("banco de volta: a aplicação reconecta sozinha", status == 200, f"{status}")


def interrupted_revocation() -> None:
    publish("teste-revogacao", "## Regra\nO armário do vestiário é liberado às sextas.")
    # Simula uma revogação que apagou o documento e caiu antes de limpar o índice.
    psql("DELETE FROM documents WHERE tenant_id = 'boreal' AND doc_id = 'teste-revogacao'")
    status, body = delete("teste-revogacao")
    remaining = psql("SELECT COUNT(*) FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'teste-revogacao'")
    check("revogação interrompida: repetir o DELETE limpa o índice", status == 200 and remaining == "0",
          f"{status} {body} trechos={remaining}")
    status, _ = delete("teste-revogacao")
    check("revogação concluída: novo DELETE -> 404", status == 404, f"{status}")


def concurrent_publish() -> None:
    content = "## Regra\nA sala de descanso fica no segundo andar.\n\n## Horário\nAberta das 8h às 18h."
    statuses: list[int] = []

    def worker(text: str) -> None:
        statuses.append(publish("teste-concorrencia", text)[0])

    threads = [threading.Thread(target=worker, args=(content,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rows = psql("SELECT COUNT(*), COUNT(DISTINCT ordinal) FROM chunks "
                "WHERE tenant_id = 'boreal' AND doc_id = 'teste-concorrencia'").split("|")
    check("4 publicações simultâneas: sem trechos duplicados",
          statuses == [200] * 4 and rows[0] == rows[1] != "0", f"status={statuses} trechos={rows}")

    v2 = content.replace("segundo", "terceiro")
    threads = [threading.Thread(target=worker, args=(text,)) for text in (content, v2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    in_documents = psql("SELECT content_hash FROM documents WHERE tenant_id = 'boreal' AND doc_id = 'teste-concorrencia'")
    in_index = psql("SELECT DISTINCT doc_hash FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'teste-concorrencia'")
    check("2 versões publicadas juntas: o índice fica com a versão gravada", in_documents == in_index,
          f"documents={in_documents[:12]} chunks={in_index[:12]}")
    delete("teste-concorrencia")


def blank_and_empty_inputs() -> None:
    status, _ = ask("tok-bruno", "   ")
    check("pergunta só com espaços -> 422", status == 422, f"{status}")
    before = psql("SELECT generation FROM knowledge_state WHERE tenant_id = 'boreal'")
    status, _ = publish("teste-vazio", "# Só o título")
    publish("teste-vazio", "# Só o título")
    after = psql("SELECT generation FROM knowledge_state WHERE tenant_id = 'boreal'")
    check("documento sem texto indexável não avança a geração", status == 200 and before == after,
          f"{status} geração {before} -> {after}")
    delete("teste-vazio")


def v1_volume_migration() -> None:
    # Recria as tabelas de cache no formato da v1 (sem empresa e sem escopo) e reinicia a aplicação.
    psql("DROP TABLE answer_cache; DROP TABLE semantic_cache; "
         "CREATE TABLE answer_cache (cache_key TEXT PRIMARY KEY, question TEXT NOT NULL, response JSONB NOT NULL, "
         "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()); "
         "CREATE TABLE semantic_cache (id BIGSERIAL PRIMARY KEY, question TEXT NOT NULL, embedding VECTOR(256) NOT NULL, "
         "response JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()); "
         "INSERT INTO answer_cache (cache_key, question, response) VALUES ('k', 'q', '{\"answer\":\"v1\"}')")
    compose("restart", "app")
    wait_healthy()
    columns = psql("SELECT COUNT(*) FROM information_schema.columns WHERE table_name IN "
                   "('answer_cache','semantic_cache') AND column_name IN ('tenant_id','scope')")
    leftovers = psql("SELECT COUNT(*) FROM answer_cache WHERE scope = ''")
    status, _ = ask("tok-bruno", "Qual o horário do refeitório?")
    check("volume da v1: a aplicação sobe, migra o cache e descarta as respostas sem escopo",
          columns == "4" and leftovers == "0" and status == 200, f"colunas={columns} sobras={leftovers} {status}")


SCENARIOS = [blank_and_empty_inputs, provider_down, hr_down, database_down, interrupted_revocation,
             concurrent_publish, v1_volume_migration]


def main() -> int:
    wait_healthy()
    for scenario in SCENARIOS:
        print(f"== {scenario.__name__}")
        try:
            scenario()
        except Exception as exc:  # o cenário não chegou ao fim: conta como falha, com o motivo
            check(f"{scenario.__name__} executou até o fim", False, f"{type(exc).__name__}: {exc}")
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} de {len(results)} verificações OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
