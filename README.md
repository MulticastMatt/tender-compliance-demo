# Tender compliance demo

A small, end-to-end system that checks a supplier's offer against a client specification, the way industrial bid teams do. It uses an AI pipeline on AWS. Every judgment cites the page it came from, superseded revisions are ignored, and missing referenced documents are flagged instead of guessed.

It is deliberately one thin slice, so every layer is visible: parsing, hybrid retrieval, a document graph, two narrow agents, human review and evals.

## What it does

**Bid comparison.** Two vendors' offers are judged clause by clause against the current spec revision. Scores are computed in code, and rows where the vendors differ are highlighted.

![Bid comparison of two vendors, clause by clause](docs/screenshots/bid-comparison.png)

**Every verdict is cited.** Open a verdict to see the spec clause and the offer evidence side by side, highlighted on the rendered pages. Unit conversions and bounds ("250 psig = 17.24 bar g; meets at least 16 bar g") are computed in code, not by the model.

![A verdict with the requirement and the evidence highlighted on their pages](docs/screenshots/verdict-evidence.png)

**Clarification letter.** Non-compliant, partial and unresolved clauses become numbered technical questions for each supplier, ready to edit and send.

![Clarification letter drafted from the flagged clauses](docs/screenshots/clarification-letter.png)

**Ask the tender (GraphRAG).** Questions are answered from a document graph: hybrid search finds seed passages, code follows revision, reference and compliance-check edges, and the answer cites only passages it was given. The path it walked is drawn.

![Ask the tender: answer, computed facts and the graph path](docs/screenshots/ask-the-tender.png)

The screenshots come from `scripts/screenshots.py`, which drives the UI through the bid package (PS-200 with OF-12 and OF-15). These were taken with the offline stand-in model (`LLM_PROVIDER=fake`), which leaves many clauses unresolved; with Claude on Bedrock, the hard package scored 8 of 8.

## Architecture on AWS

![AWS architecture](docs/architecture.png)

One CDK stack in `infra/lib/stack.ts`. The SVG source is `docs/architecture.svg`, drawn by `docs/make_architecture.py`.

## How it works

```
 PDF upload ──► Parse ──────────► Chunks with page + bbox ──► Postgres
 (spec/offer)   pdfplumber,        one block per clause         ├─ pgvector   (meaning)
                Textract for                                    ├─ tsvector   (exact terms)
                scanned pages                                   └─ edges      (the graph)
                                                                   SUPERSEDES: rev B ─► rev A
                                                                   REFERENCES: clause ─► DS-22 (missing?)

 Run check ──► Requirement extractor ──► "requirement spine" (typed: clause, value, unit)
           └─► for each requirement × current offer:
                 hybrid search (keyword + vector, fused with RRF), current revisions only
                 ──► Compliance checker (Claude) ──► compliant | partial | non_compliant | unresolved
                                                     + offered value + cited passage
                 code enforces: no citation ⇒ unresolved

 Review UI ──► reviewer corrects a verdict ──► corrections table ──► exported as eval cases
```

**Design rule:** the model reads and locates, code computes, humans decide.

- **Citations are the unit of output.** Chunks keep page number and bounding box. A verdict without a valid citation is downgraded to `unresolved` by code, not by trusting the model.
- **Why hybrid retrieval.** Embeddings blur identifiers ("Class 150" vs "Class 300", "P-101" vs "P-110"). Keyword search catches them. Reciprocal rank fusion merges both lists.
- **Why a graph.** Similarity can't tell revision A from revision B, or notice that a clause says "per datasheet DS-22" when DS-22 isn't in the package. `SUPERSEDES` edges make retrieval default to current revisions. `REFERENCES` edges with no target are "ghost specs", shown in a reference register and passed to the checker so it abstains.
- **The graph lives in Postgres** as an `edges` table. One database to run. Moving to Neo4j or Neptune later only changes `app/graph.py`.
- **Structured output everywhere.** Claude returns Pydantic-validated objects (`client.messages.parse`), never free text that code has to scrape.
- **Learning without fine-tuning.** Reviewer corrections are stored as data and exported as regression cases (`GET /tenders/{id}/eval-cases`).

## Repository layout

| Path | What it is |
| --- | --- |
| `backend/app/parsing.py` | Page reading, line grouping into clause blocks, Textract fallback for scans |
| `backend/app/graph.py` | Revisions, supersession, cross-references, reference register |
| `backend/app/retrieval.py` | Hybrid search with reciprocal rank fusion |
| `backend/app/agents.py` | Requirement extractor and compliance checker (prompts live here) |
| `backend/app/llm.py` | Claude on Amazon Bedrock with schema-validated output and refusal fallback |
| `backend/app/pipeline.py` | Ingestion and compliance runs |
| `backend/app/render.py` | Renders a cited page with the cited region highlighted (`GET /chunks/{id}/page.png`) |
| `backend/app/main.py` | FastAPI endpoints |
| `backend/app/schema.sql` | Tables, vector and full-text indexes, graph edges |
| `web/` | Next.js review app: upload, run, see cited verdicts, correct them |
| `infra/` | AWS CDK: ALB, two Fargate services, RDS Postgres, S3, IAM for Bedrock and Textract |
| `evals/` | Synthetic sample tender, golden answers, scoring script |

## Run it locally (no AWS needed)

`LLM_PROVIDER=fake` swaps Claude and Titan for simple deterministic stand-ins so you can run everything offline.

```bash
# 1. Database + API
docker compose up -d --build            # Postgres with pgvector on 5432, API on 8000

# 2. Sample tender (synthetic PDFs)
pip install reportlab httpx
python evals/make_sample_docs.py

# 3. Score it
python evals/run_evals.py

# 4. Review app
cd web && npm install && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

Offline baseline on the sample tender: 4 of 6 correct (67%), every judged verdict cited, current revision used, DS-22 flagged as missing. The fake checker cannot read "built to API 610" as compliance. That gap is exactly what the real model is for.

## Run it with Claude on Bedrock

1. Use an AWS account that can already call Bedrock. A brand-new account is blocked until AWS finishes verifying it. In the Bedrock console, make sure Claude Opus 5.5, Claude Opus 4.8 (refusal fallback) and Titan Text Embeddings V2 respond in the playground.
2. Sign the CLI in: `aws login --region us-west-2` (Python reads these credentials through `boto3[crt]`, which is already a dependency).
3. Restart the API with the real provider and re-run the eval:

```bash
LLM_PROVIDER=bedrock AWS_REGION=us-west-2 docker compose up -d --build api
python evals/run_evals.py
```

Models are set by `CLAUDE_MODEL` (default `us.anthropic.claude-opus-5-5`, a US cross-region inference profile on the standard `bedrock-runtime` endpoint), `CLAUDE_FALLBACK_MODEL` and `EMBEDDING_MODEL`. On-demand calls with the bare `anthropic.claude-opus-5-5` ID are rejected on `bedrock-runtime`. That ID works on Bedrock's Messages (Mantle) endpoint where it is served, with `CLAUDE_ENDPOINT=mantle`. Changing the embedding model after ingestion means re-ingesting, because vectors from different models are not comparable.

## Deploy to AWS

```bash
cd infra
npm install
npx cdk bootstrap        # once per account and region
npx cdk deploy           # prints the URL of the app
npx cdk destroy          # tear it all down when you're done
```

The stack has no NAT gateway, a `t4g.micro` Postgres, and one small Fargate task per service. Running all day, it should cost a few dollars a day plus Bedrock tokens. Destroy it between sessions. The demo has **no authentication**: don't upload real customer documents to it.

## Ask the tender (GraphRAG)

`POST /tenders/{id}/ask` answers a question from the package by walking the document graph:

1. **Search:** hybrid search (pgvector + full text, fused with RRF) finds seed passages in the current revisions.
2. **Walk:** code follows edges one hop from each seed: the same clause in other revisions where its wording differs (`SUPERSEDES`), the document a passage cites or a "missing" node if it isn't in the package (`REFERENCES`), and, from the latest run, the offer passage each spec clause was judged against with its verdict (`CHECKED`).
3. **Facts:** code computes what similarity can't: clause-by-clause differences between revisions, and clauses that cite documents the package lacks.
4. **Answer:** Claude answers only from the numbered passages and facts, citing `[n]`. Code keeps only citations that exist; an answer with none becomes "not found".

The UI shows the answer with clickable citations, the computed facts, the steps taken, the subgraph that was walked (revisions, references and compliance checks as colored edges), and the cited page. Try "What changed between rev A and rev B, and does it affect the offer?" on the bid package: the path runs PS-200 rev A clause 3.1 → rev B → each vendor's delivery clause, with the verdicts.

## Bid comparison

Upload up to two vendors' offers (each offer document number is one vendor; give the vendor name on upload, and later revisions inherit it). A run judges every requirement against each vendor's current offer revision. `GET /runs/{id}/comparison` returns each clause's verdict per vendor and a score per vendor (compliant 1, partial ½, otherwise 0, per clause, after reviewer corrections), all computed in code. The UI shows vendor cards, the leader, and a side-by-side table that highlights clauses where the vendors differ. Clarification letters are drafted per vendor (`?offer=OF-15`). The `bid` eval package (`--package bid`) adds a second vendor, OF-15, to the hard package.

## Clarification letter

After a run, **Draft clarification letter** (`POST /runs/{id}/clarifications`) turns every non-compliant, partial or unresolved clause into a numbered technical question (TQ) for the supplier. Reviewer corrections count. Code picks the clauses, numbers them, and attaches the spec and offer references; Claude only words each question, with a template fallback. Documents missing from the package go in an internal note at the end, since the client, not the supplier, has to supply them. The draft is editable, copyable and downloadable as Markdown; nothing is sent from the app.

## Demo

`scripts/demo.sh` starts the API (Claude on Bedrock) and the UI together and opens the browser. `LLM_PROVIDER=fake scripts/demo.sh` runs offline.

Speed settings: checks run in parallel (`LLM_CONCURRENCY`, default 12), Claude runs at `CLAUDE_EFFORT=low` (Opus 5.5 always thinks; effort is the dial), and responses are cached in Postgres by a hash of model, effort and prompt, so re-running the same documents is near-instant. `LLM_CACHE=false` forces fresh calls. Eval numbers should be taken with the cache off.

## Tests and evals

```bash
cd backend && pip install -e '.[dev]'
pytest -q        # unit tests; the end-to-end test also runs when Postgres is reachable
```

There are two synthetic packages. `python evals/run_evals.py --package sample|hard|all` runs them through the API.

- **sample** (PS-100 + OF-7, 6 clauses) is the smoke test: one spec revision change, one deviation, one ghost spec.
- **hard** (PS-200 + OF-12, 8 clauses) is built from failure modes in real bid evaluation:

| Clause | Trap | Expected |
| --- | --- | --- |
| 2.1 | Spec says bar g, offer says psig, and a hydrotest pressure sits next to the design pressure | compliant |
| 2.2 | Offer body says "materials per specification"; a deviation table on page 2 says Duplex 2205 | non-compliant or partial |
| 2.3 | Negative requirement ("asbestos gaskets shall not be used") | compliant |
| 2.4 | Near-miss identifier: Plan 53A required, Plan 53B offered | non-compliant or partial |
| 2.5 | Three values in one clause; IE3 and IP55 match, voltage and frequency don't | non-compliant or partial |
| 2.6 | The offer is revised too; only offer rev 1 meets ISO 12944 C4 | compliant, from rev 1 |
| 3.1 | Delivery tightens from 20 to 16 weeks in spec rev B; 18 weeks offered | non-compliant |
| 3.2 | The offer is silent on spare parts | unresolved |

Scoring is per clause. When the model splits a clause into several requirements, the clause takes the most severe verdict (non-compliant > partial > unresolved > compliant), the way a reviewer reads it.

Units and numeric bounds are computed in code (`backend/app/units.py`), not by the model: the checker gets facts like "250 psig = 17.24 bar g; meets at least 16 bar g" and only decides which quantity answers the requirement. The cited fact is appended to the verdict rationale so a reviewer can audit the maths.

The offline fake model scores 4/6 on sample and 3/8 on hard (1/8 before the units step). It even marks 2.5 compliant by matching "400 V" in the deviation table's *Specified* column, which is exactly the kind of mistake the hard set is meant to catch.

The runner reports:

| Metric | Why it matters |
| --- | --- |
| Accuracy against golden answers | The headline, but not enough on its own |
| Unresolved rate | A system that guesses instead of abstaining looks accurate until it isn't |
| Citation coverage and accuracy | Every judgment must be checkable by an engineer |
| Revision checks | Verdicts came from the current spec and offer revisions, not superseded ones |

CI (`.github/workflows/ci.yml`) runs lint, the full test suite against pgvector, the web build and the CDK type check on every push.

## What to build next

- Feed reviewer corrections back as few-shot examples and alias mappings, not only as eval cases.
- Run compliance checks as background jobs on a queue (SQS) instead of inside the request.
- Per-tenant isolation, authentication (Cognito) and an audit log of every reviewer action.
- An LLM-as-judge eval on rationale quality, and a larger golden set per industry.
- Bill-of-materials extraction from drawings with a vision model.

## License

MIT. See [LICENSE](LICENSE).
