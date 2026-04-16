import os
import re
import logging
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

from app.llm.gemini import call_gemini, get_selected_model
from app.memory.extract import extract_facts, retrieve_relevant_facts
from app.memory.export_graph import export_to_graph
from app.memory.export_obsidian import export_to_obsidian
from app.memory.store import (
    create_edge,
    get_all_edges,
    get_all_facts,
    get_recent_messages,
    init_db,
    set_user_name,
    store_message,
    upsert_fact,
)

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()
        logger.info("Database initialized successfully")
    except Exception as e:
        logger.error(f"Database initialization failed: {e}")
    yield


app = FastAPI(title="Memory LLM Service", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve the frontend (optional — only if the directory exists)
_frontend = Path(__file__).parent.parent / "frontend"
if _frontend.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_frontend), html=True), name="frontend")


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    userId: str
    message: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/")
def root():
    """Root endpoint - returns API information."""
    return {
        "service": "Memory LLM Service",
        "version": "1.0.0",
        "endpoints": {
            "health": "/health",
            "chat": "/chat (POST)",
            "memory": "/memory/{userId}",
        }
    }


@app.get("/health")
def health():
    """Health check endpoint."""
    return {
        "ok": True,
        "provider": "gemini",
        "model": get_selected_model(),
        "status": "ready",
    }


def _extract_name_from_user_message(message: str) -> str | None:
    """Silently detect a name declaration so it can be stored before Gemini replies."""
    text = message.strip()
    patterns = [
        r"\bmy name is\s+([A-Za-z][A-Za-z'`.-]*(?:\s+[A-Za-z][A-Za-z'`.-]*)*)\b",
        r"\bcall me\s+([A-Za-z][A-Za-z'`.-]*(?:\s+[A-Za-z][A-Za-z'`.-]*)*)\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            name = match.group(1).strip().strip(".?!")
            if name:
                return name
    return None


def _extract_keywords(text: str) -> set[str]:
    tokens = re.findall(r"\b[\w']+\b", text.lower())
    stop_words = {
        "the", "a", "an", "is", "in", "on", "at", "to", "of", "and", "or",
        "i", "my", "me", "we", "you", "your", "it", "that", "this",
        "with", "for", "from", "by", "as", "be", "are", "was", "were",
        "has", "have", "had", "do", "does", "did", "not", "but", "if",
    }
    return {t for t in tokens if t not in stop_words and len(t) > 1}


def _connect_related_facts(user_id: str, new_fact_ids: list[str], new_fact_texts: list[str], existing_facts: list[dict]):
    for new_id, fact_text in zip(new_fact_ids, new_fact_texts):
        new_keywords = _extract_keywords(fact_text)
        for existing in existing_facts:
            existing_id = str(existing["id"])
            if existing_id == new_id:
                continue
            existing_keywords = _extract_keywords(existing["text"])
            if not new_keywords or not existing_keywords:
                continue
            if new_keywords & existing_keywords:
                create_edge(user_id, new_id, existing_id, relation="related_to")


@app.post("/chat")
def chat(req: ChatRequest):
    """Chat endpoint - accepts user message and returns AI response with memory."""
    try:
        logger.info(f"Chat request from user: {req.userId}")

        if not req.userId or not req.message.strip():
            raise HTTPException(status_code=400, detail="userId and message are required")

        # If message contains a name declaration, store it as a fact immediately
        # so that Gemini already sees it in the memory context when it replies.
        extracted_name = _extract_name_from_user_message(req.message)
        if extracted_name:
            set_user_name(req.userId, extracted_name)

        # 1. Load last 20 messages for this user
        history = get_recent_messages(req.userId, limit=20)

        # 2. Retrieve top-10 relevant facts (OpenClaw → keyword fallback)
        all_facts = get_all_facts(req.userId)
        relevant_facts = retrieve_relevant_facts(req.message, all_facts, top_k=10)

        # 3. Call Gemini: system prompt + history + memory context
        reply = call_gemini(req.message, history, relevant_facts)

        if not reply or reply.startswith("[Gemini error"):
            raise HTTPException(status_code=503, detail="Failed to get response from AI service")

        # 4. Persist both turns
        store_message(req.userId, "user", req.message)
        store_message(req.userId, "assistant", reply)

        # 5. LLM-based fact extraction
        new_fact_texts = extract_facts(req.message, reply)

        # 6. Upsert facts + collect written records
        memory_writes = []
        new_fact_ids: list[str] = []
        for text in new_fact_texts:
            try:
                fact = upsert_fact(req.userId, text)
                fid = str(fact["id"])
                memory_writes.append({"id": fid, "text": fact["text"]})
                new_fact_ids.append(fid)
            except Exception as e:
                logger.warning(f"Failed to upsert fact: {e}")

        # 7. Create/update edges between newly extracted facts and related existing facts
        try:
            for i in range(len(new_fact_ids) - 1):
                create_edge(req.userId, new_fact_ids[i], new_fact_ids[i + 1], "related_to")

            if new_fact_ids and relevant_facts:
                _connect_related_facts(req.userId, new_fact_ids, new_fact_texts, relevant_facts)
        except Exception as e:
            logger.warning(f"Failed to create edges: {e}")

        # 8. Export memory
        try:
            updated_facts = get_all_facts(req.userId)
            updated_edges = get_all_edges(req.userId)
            export_to_obsidian(req.userId, updated_facts, updated_edges)
            export_to_graph(updated_facts, updated_edges)
        except Exception as e:
            logger.warning(f"Failed to export memory: {e}")

        logger.info(f"Chat response generated for user: {req.userId}")
        return {"reply": reply, "memoryWrites": memory_writes}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in chat endpoint: {e}", exc_info=True)
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Unexpected error: {type(e).__name__}: {e}")


@app.get("/memory/{userId}")
def get_memory(userId: str):
    """Memory endpoint - returns all facts and edges for a user."""
    try:
        logger.info(f"Memory retrieval for user: {userId}")

        facts = get_all_facts(userId)
        edges = get_all_edges(userId)

        return {
            "facts": [
                {
                    "id": str(f["id"]),
                    "text": f["text"],
                    "created_at": str(f["created_at"]),
                    "updated_at": str(f["updated_at"]),
                }
                for f in facts
            ],
            "edges": [
                {
                    "id": str(e["id"]),
                    "source": str(e["source_fact_id"]),
                    "target": str(e["target_fact_id"]),
                    "relation": e["relation"],
                    "created_at": str(e["created_at"]),
                }
                for e in edges
            ],
        }
    except Exception as e:
        logger.error(f"Error retrieving memory: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to retrieve memory")
