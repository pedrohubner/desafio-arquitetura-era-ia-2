import os

# Ambiente: production ou development. Qualquer outro valor é tratado como production
# (a opção mais restritiva), para que um erro de digitação nunca ligue a captura de conteúdo.
APP_ENV = os.environ.get("APP_ENV", "production").strip().lower()
if APP_ENV not in {"production", "development"}:
    APP_ENV = "production"

# Política de telemetria (ADR 0005), decidida só pelo ambiente: em development as mensagens
# enviadas ao modelo, a pergunta e a resposta vão para o trace; em production, nenhum conteúdo.
CAPTURE_CONTENT = APP_ENV == "development"

PROVIDER_BASE_URL = os.environ.get("PROVIDER_BASE_URL", "http://provider-fake:8090/openai/v1")
PROVIDER_API_KEY = os.environ.get("FAKE_OPENAI_KEY", "")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "gpt-fake-large")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-fake")
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSIONS", "256"))

# Tempo máximo de cada chamada. A pior pergunta faz embeddings + RH + chat em sequência, e a soma
# (8 + 5 + 15 = 28 s) fica abaixo do proxy_read_timeout de 30 s da borda: o cliente recebe o erro
# da aplicação (503) em vez de um 504 da borda com a aplicação ainda trabalhando.
EMBEDDING_TIMEOUT_S = 8.0
CHAT_TIMEOUT_S = 15.0
HR_TIMEOUT_S = 5.0

HR_BASE_URL = os.environ.get("HR_BASE_URL", "http://hr-fake:8091")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://vereda:vereda@postgres:5432/vereda")
KNOWLEDGE_BASE_DIR = os.environ.get("KNOWLEDGE_BASE_DIR", "/srv/knowledge_base")

SEMANTIC_CACHE_THRESHOLD = float(os.environ.get("SEMANTIC_CACHE_THRESHOLD", "0.92"))
RETRIEVAL_TOP_K = int(os.environ.get("RETRIEVAL_TOP_K", "4"))
CHUNK_MAX_CHARS = 1200

OTEL_SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", "vereda-assistant")
OTEL_EXPORTER_OTLP_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4318")

TENANT_NAMES = {
    "estrela": "Padaria Estrela",
    "boreal": "Metalúrgica Boreal",
}
