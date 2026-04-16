# Memory LLM Service

A FastAPI microservice with long-term memory, powered by Google Gemini, PostgreSQL, Obsidian export, and Graphihy export.

---

## Project Structure

```
services/memory-llm/
├── app/
│   ├── main.py                  # FastAPI app + all endpoints
│   ├── llm/
│   │   └── gemini.py            # Gemini API wrapper
│   └── memory/
│       ├── store.py             # Postgres CRUD (messages, facts, edges)
│       ├── extract.py           # LLM fact extraction + OpenClaw retrieval
│       ├── export_obsidian.py   # Obsidian vault export
│       └── export_graph.py      # Graphihy graph.json export
├── frontend/
│   ├── index.html               # Chat UI
│   ├── style.css
│   └── app.js
├── scripts/
│   └── openclaw_smoke.sh        # OpenClaw smoke test
├── exports/                     # graph.json written here
├── vault/                       # Obsidian vault written here
├── docker-compose.yml
├── requirements.txt
├── .env.example
└── docs/
    ├── obsidian-graph.png
    └── graphihy-graph.png
```

---

## 1. Prerequisites

- Python 3.11+
- Docker + Docker Compose
- A Gemini API key → https://aistudio.google.com/app/apikey

---

## 2. Setup

### Clone / enter the project directory

```bash
cd services/memory-llm
```

### Copy and fill in env vars

```bash
cp .env.example .env
```

Open `.env` and set your `GEMINI_API_KEY`:

```env
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-1.5-flash
DATABASE_URL=postgresql://memory:memory@localhost:5432/memory
EXPORT_VAULT_PATH=./vault
EXPORT_GRAPH_PATH=./exports/graph.json
```

---

## 3. Start PostgreSQL with Docker

```bash
docker compose up -d
```

Wait for Postgres to be healthy (5–10 seconds), then verify:

```bash
docker compose ps
```

---

## 4. Install Python dependencies

```bash
pip install -r requirements.txt
```

---

## 5. Run the backend

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The API is now at: `http://localhost:8000`

Interactive docs: `http://localhost:8000/docs`

---

## 6. Open the frontend

Just double-click `frontend/index.html` in your file browser, or open it in your browser:

```
file:///path/to/services/memory-llm/frontend/index.html
```

> The frontend calls `http://localhost:8000` directly. No build step needed.

---

## 7. API Endpoints

### Health check

```bash
curl http://localhost:8000/health
```

Response:
```json
{ "ok": true, "provider": "gemini", "model": "gemini-1.5-flash" }
```

### Chat

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"userId": "u1", "message": "My name is Alex and I love Python."}'
```

Response:
```json
{
  "reply": "Nice to meet you, Alex! ...",
  "memoryWrites": [
    { "id": "uuid-here", "text": "User's name is Alex" },
    { "id": "uuid-here", "text": "User loves Python" }
  ]
}
```

### View memory

```bash
curl http://localhost:8000/memory/u1
```

Response:
```json
{
  "facts": [...],
  "edges": [...]
}
```

---

## 8. Postman

Import these as a Postman collection:

| Method | URL | Body |
|--------|-----|------|
| GET | `http://localhost:8000/health` | — |
| POST | `http://localhost:8000/chat` | `{"userId":"u1","message":"Hello!"}` |
| GET | `http://localhost:8000/memory/u1` | — |

---

## 9. Obsidian Usage

After sending at least one chat message, the vault is written to:

```
services/memory-llm/vault/<userId>/facts/<factId>.md
```

### How to open in Obsidian

1. Download and install Obsidian → https://obsidian.md
2. Open Obsidian → click **"Open folder as vault"**
3. Select the folder: `services/memory-llm/vault`
4. Navigate to a user folder and open any `.md` fact note
5. Switch to **Graph view** (left sidebar icon) to see the memory graph

> Fact notes link to each other using `[[wikilinks]]` — these appear as edges in Obsidian's graph.

Screenshot of the graph view should be saved to: `docs/obsidian-graph.png`

---

## 10. Graphihy Import

After a chat, the file is written to:

```
services/memory-llm/exports/graph.json
```

### Format

```json
{
  "nodes": [
    { "id": "uuid", "label": "User loves Python…" }
  ],
  "edges": [
    { "source": "uuid", "target": "uuid", "label": "related_to" }
  ]
}
```

### Steps to import into Graphihy

1. Go to https://graphihy.com (or your local Graphihy instance)
2. Click **Import** → **JSON**
3. Upload `services/memory-llm/exports/graph.json`
4. The memory graph renders as an interactive node graph

Screenshot should be saved to: `docs/graphihy-graph.png`

---

## 11. OpenClaw (Clawbot)

OpenClaw is used in the **fact retrieval step** (`app/memory/extract.py → _openclaw_retrieve`). On each `/chat` request, it ranks stored facts by relevance to the user's message. If OpenClaw is not installed, the service automatically falls back to keyword matching.

### Install OpenClaw

```bash
# Option 1 — pip
pip install clawbot

# Option 2 — npm
npm install -g openclaw
```

### Run the smoke test

```bash
bash scripts/openclaw_smoke.sh
```

This verifies the CLI is on PATH and prints version/help output.

### Where OpenClaw is used in code

```
app/memory/extract.py
  └── retrieve_relevant_facts()
        └── _openclaw_retrieve()   ← calls: openclaw search --query "..." --top 10
```

---

## 12. How memory works

```
POST /chat
  ├── Load last 20 messages from Postgres
  ├── Retrieve top-10 relevant facts (OpenClaw → keyword fallback)
  ├── Call Gemini (system prompt + history + facts as context)
  ├── Store user message + assistant reply
  ├── Extract 1–5 new facts via Gemini (LLM-based)
  ├── Upsert facts into Postgres
  ├── Create edges between new facts
  ├── Export Obsidian vault  →  vault/<userId>/facts/<factId>.md
  └── Export graph           →  exports/graph.json
```

---

## 13. Stopping

```bash
docker compose down
```

To also remove the database volume:

```bash
docker compose down -v
```
