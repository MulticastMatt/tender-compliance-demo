#!/usr/bin/env bash
# Start the API (Claude on Bedrock) and the review UI together. Ctrl+C stops both.
# Usage: scripts/demo.sh            (Bedrock, profile "bedrock")
#        LLM_PROVIDER=fake scripts/demo.sh   (offline)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/.venv/bin/activate"

export AWS_PROFILE="${AWS_PROFILE:-bedrock}" AWS_REGION="${AWS_REGION:-us-west-2}"
export LLM_PROVIDER="${LLM_PROVIDER:-bedrock}" DATABASE_URL="${DATABASE_URL:-postgresql:///tcd}"
export INIT_SCHEMA=true CORS_ORIGINS=http://localhost:3000

if [[ "$LLM_PROVIDER" != fake ]] && ! aws sts get-caller-identity >/dev/null 2>&1; then
  echo "AWS sign-in expired; running aws login --profile $AWS_PROFILE"
  aws login --profile "$AWS_PROFILE"
fi
# Sample PDFs are committed; only generate them on a fresh checkout.
[[ -f "$ROOT/evals/samples/OF-15_rev0.pdf" ]] || python "$ROOT/evals/make_sample_docs.py" >/dev/null

(cd "$ROOT/backend" && uvicorn app.main:app --port 8000) &
API=$!
(cd "$ROOT/web" && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev) &
WEB=$!
trap 'kill $API $WEB 2>/dev/null' EXIT INT TERM

until curl -sf localhost:8000/health >/dev/null; do sleep 1; done
until curl -sf localhost:3000 >/dev/null; do sleep 1; done
echo
echo "Ready: http://localhost:3000  (provider: $LLM_PROVIDER)"
echo "Demo files: $ROOT/evals/samples  (PS-200 rev A/B, OF-12 rev 0/1)"
open http://localhost:3000 2>/dev/null || true
wait
