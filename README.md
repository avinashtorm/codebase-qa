# Codebase Q&A

Ask questions about a GitHub repository in plain English, such as *"Where is login handled?"*, and get an answer that
cites the exact files and line ranges, with the cited code shown and linked to GitHub at the indexed commit.

**Live demo:** <https://codebase-qa-avinash.indiasouthcentral.cloudapp.azure.com>. It runs on a single Azure VM with
Docker Compose and Caddy.

## What it does

- **Cited answers:** code is split into functions and classes with tree-sitter, embedded and stored in Chroma. Gemini
  answers from the retrieved blocks, and citations outside those blocks are dropped.
- **Chat:** follow-up questions are rewritten into standalone ones, answers stream as they are written, and every
  answer has a high / medium / low confidence badge.
- **Speed:** re-indexing embeds only changed files (`git diff`), with an embedding cache and an answer cache.
- **Safety:** repository text is treated as untrusted data, keys and the system prompt are blocked from answers, private
  repository tokens are never stored or logged, and requests are rate limited per visitor.

## How it works

```mermaid
flowchart LR
    G[GitHub URL] --> CL[Shallow clone] --> TS[Tree-sitter chunks] --> EM[bge-small embeddings] --> CH[(Chroma)]
    Q[Question + history] --> RW[Follow-up rewrite] --> R[Vector search<br/>tests and generated code x0.9]
    CH --> R
    R --> GEN[Gemini, streamed JSON] --> V[Citation check + output guard] --> C[Answer + confidence]
```

## Results

Test repository: [fastapi/full-stack-fastapi-template](https://github.com/fastapi/full-stack-fastapi-template) at
`7257e606`. 15 held-out questions with known answer locations, used only for the final comparison.

| Retrieval on held-out questions | Hit@1 | Hit@5 | Recall@10 | MRR |
|---|---|---|---|---|
| Baseline: 40-line chunks + vector search | 0.200 | 0.667 | 0.700 | 0.364 |
| Tree-sitter chunks + down-weighting | **0.533** | **0.800** | **0.800** | **0.619** |

Hit@1 is how often the top search result is the right code. It is a retrieval measure, not a share of correct answers.

```bash
.venv/Scripts/python -m eval.run --config baseline --chunker fixed --set hygiene=false --split held_out
```
```bash
.venv/Scripts/python -m eval.run --config final --chunker treesitter --split held_out
```

**Re-indexing and load** ([eval/benchmarks](eval/benchmarks)). These were measured on an earlier version that also
built a keyword index and a repository overview, and have not been re-run since those were removed.

| Measurement | Result |
|---|---|
| Full rebuild (212 files), cold | 122 s to 134 s |
| Incremental re-index after 10 upstream commits (15 files) | 17 s |
| Full rebuild with a warm embedding cache | 6.8 s |
| 20 concurrent users on a laptop, LLM mocked | 0 failures, p95 2.8 s |

## Deployment

On a VM with Docker, copy `.env.example` to `.env`, set `GEMINI_API_KEY`, `DEMO_PASSWORD` and `DOMAIN`, then run:

```bash
docker compose up -d --build
```

Caddy gets the HTTPS certificate for `DOMAIN` automatically. To update, `git pull` and run the same command.

## API

| Method and path | Purpose |
|---|---|
| `GET /health` | Status and visitor limits |
| `POST /repos` `{"url", "github_token"}` | Index a repository, or reuse an existing index |
| `GET /repos` | Repositories visible to this visitor |
| `POST /repos/{id}/reindex` | Incremental re-index (owner password) |
| `GET /jobs/{id}` | Job status and result |
| `POST /ask` `{"repo_id", "question", "history"}` | Answer with citations and confidence |
| `POST /ask/stream` | The same, streamed as `delta` lines and one `final` line |

## Project layout

```
codebase_qa/
  ingestion/    clone a GitHub repository and pick the files to index
  chunking/     split code into functions and classes
  retrieval/    embeddings, vector store and search
  generation/   prompt, Gemini, citations, follow-ups, confidence, safety
  indexing/     index and re-index repositories, clean up old ones
  api/          FastAPI endpoints, rate limits, answer cache
  qa.py         the question-to-answer flow
  container.py  wires the parts together
frontend/       Streamlit app
eval/           question set, accuracy harness, load test, results
```

## Limitations

- The evaluation is small (15 held-out questions, so one question is 0.067) and the author wrote the questions.
- Tree-sitter rules cover Python, JS, TS/TSX, Go and Java; other files are split into 40-line windows.
- One process, one indexing worker and in-memory jobs and rate limits: fine for a demo, not for heavy traffic.

## Run it in VS Code (Windows)

Open the project folder in VS Code and open a terminal with ``Ctrl+` ``. You need Python 3.11, git and a Google AI
Studio API key.

**First time only:**

```powershell
pip install uv
uv venv --python 3.11 .venv
uv pip install --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu -r requirements-dev.txt
copy .env.example .env
```

Open `.env` and set `GEMINI_API_KEY`. Skip the `copy` line if you already have a `.env` file, so you don't overwrite it.

**Every time, terminal 1 (backend):**

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\.venv\Scripts\Activate.ps1
python -m uvicorn codebase_qa.api.app:app --port 8000
```

**Terminal 2 (screen).** Click the `+` button in the terminal panel:

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\.venv\Scripts\Activate.ps1
streamlit run frontend/app.py
```

Open <http://localhost:8501> in your browser. Press `Ctrl+C` in each terminal to stop.

