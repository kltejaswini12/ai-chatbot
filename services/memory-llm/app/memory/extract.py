import re
import json
import subprocess
import logging
from typing import List

import requests

logger = logging.getLogger(__name__)

# Import shared constants/helpers from gemini module (avoids duplication)
from app.llm.gemini import API_KEY, API_ENDPOINT, _get_model_name, _post_with_retry


# ---------------------------------------------------------------------------
# Heuristic fact extraction (no API — always works)
# ---------------------------------------------------------------------------

# (regex, template) pairs — {} is replaced with the captured group
_HEURISTIC_PATTERNS = [
    (r"\bmy name is\s+([A-Za-z][A-Za-z'\s.-]{1,30}?)(?:[.,!?]|$)", "User's name is {}"),
    (r"\bi(?:'m| am)\s+(\d{1,2})\s+years?\s+old", "User is {} years old"),
    (r"\bi(?:'m| am)\s+a\s+([A-Za-z][A-Za-z\s]{2,35}?)(?:[.,]|$)", "User is a {}"),
    (r"\bi work (?:as|at)\s+([A-Za-z][A-Za-z\s,&.'-]{2,40}?)(?:[.,]|$)", "User works as/at {}"),
    (r"\bi(?:'m| am) from\s+([A-Za-z][A-Za-z\s,'-]{2,35}?)(?:[.,]|$)", "User is from {}"),
    (r"\bi live in\s+([A-Za-z][A-Za-z\s,'-]{2,35}?)(?:[.,]|$)", "User lives in {}"),
    (r"\bi(?:'m| am) studying\s+([A-Za-z][A-Za-z\s,'-]{2,35}?)(?:[.,]|$)", "User is studying {}"),
    (r"\bi (?:like|love|enjoy|prefer)\s+([A-Za-z][A-Za-z\s,'-]{2,40}?)(?:[.,]|$)", "User likes {}"),
    (r"\bmy (?:favorite|favourite)\s+\w+\s+is\s+([A-Za-z][A-Za-z\s,'-]{1,35}?)(?:[.,]|$)", "User's favourite is {}"),
    (r"\bi(?:'m| am) interested in\s+([A-Za-z][A-Za-z\s,'-]{2,35}?)(?:[.,]|$)", "User is interested in {}"),
    (r"\bi(?:'m| am) learning\s+([A-Za-z][A-Za-z\s,'-]{2,35}?)(?:[.,]|$)", "User is learning {}"),
    (r"\bmy goal is\s+(?:to\s+)?([A-Za-z][A-Za-z\s,'-]{2,50}?)(?:[.,]|$)", "User's goal is to {}"),
]


def _extract_facts_heuristic(user_message: str) -> List[str]:
    """Extract facts from the user message using regex patterns — no API needed."""
    facts = []
    text = user_message.strip()
    for pattern, template in _HEURISTIC_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            value = m.group(1).strip().rstrip(".,!?").strip()
            if value:
                facts.append(template.format(value))
    return facts[:5]


# ---------------------------------------------------------------------------
# Fact extraction (LLM-based with heuristic fallback)
# ---------------------------------------------------------------------------

def extract_facts(user_message: str, assistant_reply: str) -> List[str]:
    """
    Extract 1–5 facts about the user from this exchange.

    Strategy:
    1. Always run heuristic extraction on the user message (free, instant).
    2. Attempt LLM extraction via Gemini for richer facts.
    3. Merge both sets, de-duplicate, return up to 5 facts.
    4. If LLM fails (quota / network), heuristic facts are still saved.
    """
    heuristic_facts = _extract_facts_heuristic(user_message)

    llm_facts: List[str] = []
    if API_KEY:
        prompt = (
            "You are a memory extraction agent.\n"
            "Read the conversation below and extract 1 to 5 important facts about the USER.\n"
            "Facts must be:\n"
            "- Specific and short (one sentence)\n"
            "- About the user's preferences, background, goals, or stated information\n"
            "- Written in third-person (e.g. 'User likes Python')\n\n"
            "Return ONLY a valid JSON array of strings. No markdown, no extra text.\n"
            "If there are no extractable facts, return: []\n\n"
            f"User: {user_message}\n"
            f"Assistant: {assistant_reply}\n\n"
            "JSON array:"
        )

        model = _get_model_name()
        url = f"{API_ENDPOINT}/{model}:generateContent?key={API_KEY}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 256},
        }

        try:
            response = _post_with_retry(url, payload)
            response.raise_for_status()
            result = response.json()

            if "candidates" in result and result["candidates"]:
                parts = result["candidates"][0].get("content", {}).get("parts", [])
                if parts and "text" in parts[0]:
                    raw = parts[0]["text"].strip()
                    raw = re.sub(r"^```[a-z]*\n?", "", raw).rstrip("` \n")
                    match = re.search(r"\[.*?\]", raw, re.DOTALL)
                    if match:
                        parsed = json.loads(match.group())
                        llm_facts = [str(f).strip() for f in parsed if str(f).strip()][:5]
        except requests.exceptions.HTTPError as e:
            try:
                logger.warning(f"Fact extraction API error: {e.response.json()}")
            except Exception:
                logger.warning(f"Fact extraction HTTP error: {e.response.status_code}")
        except Exception as e:
            logger.warning(f"Fact extraction error: {e}")

    # Merge: LLM facts first (richer), then heuristic facts not already covered
    seen = {f.lower() for f in llm_facts}
    merged = list(llm_facts)
    for f in heuristic_facts:
        if f.lower() not in seen:
            merged.append(f)
            seen.add(f.lower())

    if merged:
        logger.info(f"Extracted {len(merged)} fact(s) (llm={len(llm_facts)}, heuristic={len(heuristic_facts)})")
    return merged[:5]


# ---------------------------------------------------------------------------
# Fact retrieval — OpenClaw preferred, keyword fallback
# ---------------------------------------------------------------------------

# Queries that ask Gemini to recall anything about the user — return ALL facts
_BROAD_RECALL_PATTERNS = re.compile(
    r"\b("
    r"what do (i|you)|tell me about (me|myself|yourself)|what (do|did) you (know|remember|recall|store)"
    r"|what are my|what's my|what is my|who am i|about me|my (name|age|job|hobby|hobbies|interest"
    r"|preference|like|dislike|favorite|favourite|work|profession|city|country|language|goal)"
    r")\b",
    re.IGNORECASE,
)


def retrieve_relevant_facts(query: str, facts: list, top_k: int = 10) -> list:
    """
    Return the most relevant facts for *query*.

    Strategy (in order):
    1. If the query is a broad recall ("what do you know about me?", "what are my interests?"),
       return ALL stored facts so Gemini has the full picture.
    2. Try OpenClaw if available.
    3. Fall back to keyword scoring.
    4. If keyword scoring returns nothing (no overlap), return all facts as a last resort
       so the model always has context to work with.
    """
    if not facts:
        return []

    # Broad recall — give Gemini everything
    if _BROAD_RECALL_PATTERNS.search(query):
        logger.debug("[retrieve] broad recall query — returning all facts")
        return facts[:top_k]

    # OpenClaw (semantic)
    try:
        result = _openclaw_retrieve(query, facts, top_k)
        if result:
            logger.info(f"[retrieve] OpenClaw returned {len(result)} facts")
            return result
    except Exception as exc:
        logger.debug(f"[retrieve] OpenClaw unavailable ({exc}), falling back to keyword match")

    # Keyword scoring
    keyword_results = _keyword_retrieve(query, facts, top_k)
    if keyword_results:
        return keyword_results

    # No keyword overlap at all — pass all facts so Gemini never answers blind
    logger.debug("[retrieve] no keyword overlap — returning all facts as fallback")
    return facts[:top_k]


def _openclaw_retrieve(query: str, facts: list, top_k: int) -> list:
    """
    Call the OpenClaw CLI (openclaw) to rank facts by relevance.
    Expects `openclaw` on PATH; raises if not available.
    """
    corpus_lines = [f"{i}: {f['text']}" for i, f in enumerate(facts)]
    corpus = "\n".join(corpus_lines)

    result = subprocess.run(
        ["openclaw", "search", "--query", query, "--top", str(top_k)],
        input=corpus,
        capture_output=True,
        text=True,
        timeout=15,
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "non-zero exit")

    # Parse indices from output lines like "0: User likes Python"
    selected = []
    for line in result.stdout.strip().splitlines():
        m = re.match(r"^(\d+):", line.strip())
        if m:
            idx = int(m.group(1))
            if 0 <= idx < len(facts):
                selected.append(facts[idx])

    return selected[:top_k]


def _keyword_retrieve(query: str, facts: list, top_k: int) -> list:
    """Score facts by keyword overlap with the query."""
    stop_words = {
        "the", "a", "an", "is", "in", "on", "at", "to", "of", "and", "or",
        "i", "my", "me", "we", "you", "your", "it", "that", "this",
    }
    query_words = {w for w in query.lower().split() if w not in stop_words}

    scored = []
    for fact in facts:
        fact_words = {w for w in fact["text"].lower().split() if w not in stop_words}
        score = len(query_words & fact_words)
        if score > 0:
            scored.append((score, fact))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [f for _, f in scored[:top_k]]
