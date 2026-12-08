"""Embeddings: Amazon Titan Text Embeddings v2 on Bedrock, or a deterministic fake for offline use."""

from __future__ import annotations

import hashlib
import json
import math
import re

from .config import settings

_TOKEN = re.compile(r"[a-z0-9]+")


def _fake_embed(text: str, dim: int) -> list[float]:
    """Hashing-trick bag of words. Not semantic, but stable and good enough for tests."""
    vec = [0.0] * dim
    for tok in _TOKEN.findall(text.lower()):
        h = int(hashlib.sha1(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0 if (h >> 1) & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed(texts: list[str]) -> list[list[float]]:
    dim = settings.embedding_dim
    if settings.llm_provider == "fake":
        return [_fake_embed(t, dim) for t in texts]
    import boto3

    client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
    out = []
    for t in texts:
        body = json.dumps({"inputText": t[:8000], "dimensions": dim, "normalize": True})
        resp = client.invoke_model(modelId=settings.embedding_model, body=body)
        out.append(json.loads(resp["body"].read())["embedding"])
    return out
