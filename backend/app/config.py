"""Settings read from the environment. Nothing secret lives in code."""

import os
from dataclasses import dataclass
from urllib.parse import quote


def _database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    # In AWS, ECS injects the RDS secret's fields as separate variables.
    if os.getenv("DB_HOST"):
        user = quote(os.environ["DB_USER"])
        password = quote(os.environ["DB_PASSWORD"], safe="")
        port = os.getenv("DB_PORT", "5432")
        return f"postgresql://{user}:{password}@{os.environ['DB_HOST']}:{port}/{os.getenv('DB_NAME', 'tcd')}"
    return "postgresql://tcd:tcd@localhost:5432/tcd"


@dataclass(frozen=True)
class Settings:
    database_url: str = _database_url()
    # "bedrock" calls Claude and Titan on Amazon Bedrock; "fake" runs offline for tests and demos.
    llm_provider: str = os.getenv("LLM_PROVIDER", "fake")
    aws_region: str = os.getenv("AWS_REGION", "us-west-2")
    # Claude on Bedrock. Default: bedrock-runtime with a US cross-region inference profile,
    # verified working in us-west-2 (Dec 2026). Bare "anthropic.*" IDs need CLAUDE_ENDPOINT=mantle.
    claude_model: str = os.getenv("CLAUDE_MODEL", "us.anthropic.claude-opus-5-5")
    # Which Bedrock endpoint serves Claude: "mantle" (Messages API endpoint, IDs like
    # anthropic.claude-opus-5-5) or "runtime" (bedrock-runtime, often needs an inference
    # profile ID such as us.anthropic.claude-opus-5-5). Use whichever your account accepts.
    claude_endpoint: str = os.getenv("CLAUDE_ENDPOINT", "runtime")
    # Used only if the main model declines a request (stop_reason == "refusal").
    claude_fallback_model: str = os.getenv("CLAUDE_FALLBACK_MODEL", "us.anthropic.claude-opus-4-8")
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "amazon.titan-embed-text-v2:0")
    embedding_dim: int = 1024
    # Local folder for uploads in development; an S3 bucket in AWS.
    storage_dir: str = os.getenv("STORAGE_DIR", "./data")
    s3_bucket: str | None = os.getenv("S3_BUCKET")
    # Use Amazon Textract instead of pdfplumber for scanned pages.
    # Apply schema.sql at startup (idempotent). On in AWS, where nothing else creates the tables.
    init_schema: bool = os.getenv("INIT_SCHEMA", "false").lower() == "true"
    llm_timeout: float = float(os.getenv("LLM_TIMEOUT", "90"))
    llm_concurrency: int = int(os.getenv("LLM_CONCURRENCY", "12"))
    # Opus 5.5 always thinks; effort is the only dial. These are narrow read-and-locate tasks.
    claude_effort: str = os.getenv("CLAUDE_EFFORT", "low")
    llm_cache: bool = os.getenv("LLM_CACHE", "true").lower() == "true"
    use_textract: bool = os.getenv("USE_TEXTRACT", "false").lower() == "true"


settings = Settings()
