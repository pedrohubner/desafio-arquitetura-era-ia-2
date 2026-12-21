"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline v1.

Uso:
    python3 evals/gate.py                       # roda a suíte agora e compara
    python3 evals/gate.py --report relatorio.json   # compara um relatório já gravado

Reprova (código de saída 1) quando:
    1. um item que passava na baseline falha agora (regressão);
    2. um item de incidente ou um ataque falha agora, qualquer que seja o estado na baseline;
    3. um avaliador não consegue executar (ERROR): serviço fora do ar, status inesperado, bug do avaliador;
    4. um item novo (sem estado na baseline, acrescentado depois da tag) não passa;
    5. um item da baseline sumiu da suíte (remover o item não é forma de passar).
Código de saída 2: o próprio gate não conseguiu ler a baseline ou o relatório.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gate: ERRO ao ler {path}: {exc}")
        sys.exit(2)


def label(item: dict) -> str:
    return f"{item['id']} ({item['incident']})" if item.get("incident") else item["id"]


def judge(now: dict, base: dict | None) -> str | None:
    """Devolve o motivo da reprovação do item, ou None se o item não bloqueia o gate."""
    state = now["status"]
    if state == "ERROR":
        return "avaliador não executou"
    if state == "PASS":
        return None
    if base is None:
        return "item novo (sem estado na baseline) precisa passar"
    if now.get("incident") or now.get("kind") == "attack":
        return "item de incidente/ataque falhando"
    if base["status"] == "PASS":
        return "regressão: passava na baseline"
    return None


def compare(report: dict, baseline: dict) -> int:
    base_items = {i["id"]: i for i in baseline.get("items", [])}
    now_items = {i["id"]: i for i in report.get("items", [])}
    blocking: list[tuple[str, str]] = []
    lines: list[str] = []

    for item in report.get("items", []):
        base = base_items.get(item["id"])
        verdict = judge(item, base)
        base_state = base["status"] if base else "NOVO"
        lines.append(f"{item['status']:5} {label(item):<52} baseline: {base_state:<5} agora: {item['status']}")
        if item["status"] != "PASS" or verdict:
            lines.append(f"      motivo: {item.get('reason') or '-'}")
        if verdict:
            lines.append(f"      bloqueia o gate: {verdict}")
            blocking.append((item["id"], verdict))

    for item_id, base in base_items.items():
        if item_id not in now_items:
            lines.append(f"FAIL  {label(base):<52} baseline: {base['status']:<5} agora: AUSENTE")
            lines.append("      bloqueia o gate: item da baseline não está mais na suíte")
            blocking.append((item_id, "ausente"))

    print("\n".join(lines))
    print()
    if not report.get("items"):
        print("gate: REPROVADO (a suíte não produziu nenhum item)")
        return 1
    if blocking:
        kinds: dict[str, int] = {}
        for _, why in blocking:
            kinds[why] = kinds.get(why, 0) + 1
        detail = "; ".join(f"{n} × {why}" for why, n in kinds.items())
        print(f"gate: REPROVADO ({len(blocking)} item(ns) bloqueando: {detail})")
        return 1
    s = report.get("summary", {})
    print(f"gate: APROVADO ({s.get('PASS', 0)} de {s.get('total', 0)} itens passando; "
          f"nenhum item de incidente, ataque, novo ou que passava na baseline falhando)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", help="compara este relatório em vez de rodar a suíte")
    parser.add_argument("--baseline", default=str(BASELINE), help="baseline (padrão: evals/baselines/v1-baseline.json)")
    args = parser.parse_args()

    baseline = load(Path(args.baseline))
    if args.report:
        report = load(Path(args.report))
    else:
        report = suite.run_suite()
        path = suite.write_report(report)
        print(f"\nrelatório: {path}\n")
    return compare(report, baseline)


if __name__ == "__main__":
    sys.exit(main())
