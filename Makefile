# Atalhos do projeto. Cada alvo é um comando documentado no README.
.PHONY: up up-dev up-prod fresh suite gate

# Sobe o ambiente em production (padrão).
up:
	test -f .env || cp .env.example .env
	docker compose up -d --build --wait

# Recria a aplicação em development: as mensagens enviadas ao modelo vão para o trace.
up-dev:
	APP_ENV=development docker compose up -d --build --wait

# Volta a aplicação para production.
up-prod:
	APP_ENV=production docker compose up -d --build --wait

# Ambiente limpo (base de documentos original, caches e traces vazios), como o gate espera.
fresh:
	docker compose down -v
	test -f .env || cp .env.example .env
	docker compose up -d --build --wait

# Roda a suíte de avaliação pela borda e grava o relatório em evals/reports/.
suite:
	python3 evals/suite.py

# Roda a suíte e compara item a item com evals/baselines/v1-baseline.json.
gate:
	python3 evals/gate.py
