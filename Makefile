# Atalhos do projeto. Cada alvo é um comando documentado no README.
.PHONY: suite gate

# Roda a suíte de avaliação pela borda e grava o relatório em evals/reports/.
suite:
	python3 evals/suite.py

# Roda a suíte e compara item a item com evals/baselines/v1-baseline.json.
gate:
	python3 evals/gate.py
