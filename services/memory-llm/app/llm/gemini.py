import os
import time
import logging
import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

API_KEY = os.getenv("GEMINI_API_KEY", "")
PREFERRED_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
API_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"

# Module-level cache
_available_models = None
_selected_model = None


def _get_available_models() -> dict:
    """Fetch list of models that support generateContent from the Gemini API."""
    global _available_models
    if _available_models is not None:
        return _available_models

    try:
        url = f"{API_ENDPOINT}?key={API_KEY}"
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        result = response.json()

        _available_models = {}
        for model in result.get("models", []):
            name = model.get("name", "")
            methods = model.get("supportedGenerationMethods", [])
            if "generateContent" in methods:
                model_id = name.replace("models/", "")
                _available_models[model_id] = model

        return _available_models
    except Exception as e:
        logger.warning(f"Could not fetch available models: {e}")
        return {}


def _get_model_name() -> str:
    """Return the best available Gemini model name."""
    global _selected_model

    if _selected_model is not None:
        return _selected_model

    available = _get_available_models()

    # Try preferred model first, then with -latest suffix
    for candidate in [PREFERRED_MODEL, f"{PREFERRED_MODEL}-latest"]:
        if candidate in available:
            _selected_model = candidate
            return _selected_model

    # Ordered fallback list
    for alt in [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-1.5-pro-latest",
        "gemini-1.5-pro",
        "gemini-1.5-flash-latest",
        "gemini-1.5-flash",
        "gemini-pro",
    ]:
        if alt in available:
            _selected_model = alt
            logger.info(f"Using available model: {alt}")
            return _selected_model

    # Last resort: trust the env value and let the API respond
    logger.warning(f"Preferred model '{PREFERRED_MODEL}' not found in list; trying anyway.")
    _selected_model = PREFERRED_MODEL
    return _selected_model


def get_selected_model() -> str:
    """Public accessor for the currently selected model name."""
    return _get_model_name()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _build_system_text(facts: list) -> str:
    if facts:
        facts_text = "\n".join(f"  - {f['text']}" for f in facts)
        memory_section = (
            "\n\n## What you remember about this user (MEMORY)\n"
            "These facts were extracted from previous conversations. "
            "Use them to personalise your answers. When the user asks about themselves "
            "(name, preferences, job, hobbies, goals, etc.) answer DIRECTLY from these facts — "
            "do NOT say you don't know if the answer is present below.\n\n"
            f"{facts_text}"
        )
    else:
        memory_section = (
            "\n\n## Memory\n"
            "You have no stored facts about this user yet. "
            "Answer their questions normally; if they ask what you remember about them, "
            "say you don't have any saved facts yet and invite them to share."
        )

    return (
        "You are a knowledgeable, friendly AI assistant with persistent long-term memory.\n\n"
        "## How you behave\n"
        "1. **Answer any question** the user asks — about science, history, coding, maths, "
        "current events, recipes, advice, creative writing, or anything else. "
        "You are a general-purpose assistant first.\n"
        "2. **Personalise with memory** — before replying, check the MEMORY section below. "
        "If stored facts are relevant to the question, weave them in naturally.\n"
        "3. **Be direct about memory** — if the user asks what you remember about them, "
        "summarise the stored facts clearly. Never pretend facts don't exist.\n"
        "4. **Be concise and warm** — give useful, well-structured answers. "
        "Avoid unnecessary filler."
        f"{memory_section}"
    )


def _build_contents(history: list, user_message: str) -> list:
    contents = []
    for msg in history:
        role = "user" if msg["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": msg["content"]}]})
    contents.append({"role": "user", "parts": [{"text": user_message}]})
    return contents


def _parse_response(result: dict) -> str | None:
    candidates = result.get("candidates", [])
    if candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        if parts and "text" in parts[0]:
            return parts[0]["text"]
    return None


def _get_error_message(response: requests.Response) -> str:
    try:
        return response.json().get("error", {}).get("message", f"HTTP {response.status_code}")
    except Exception:
        return f"HTTP {response.status_code}"


def _get_retry_delay(response: requests.Response) -> float:
    """Parse the retryDelay (e.g. '28s') from a 429 response, defaulting to 60s."""
    try:
        details = response.json().get("error", {}).get("details", [])
        for detail in details:
            delay = detail.get("retryDelay", "")
            if delay:
                return float(delay.rstrip("s"))
    except Exception:
        pass
    return 60.0


def _post_with_retry(url: str, payload: dict, max_retries: int = 3, timeout: int = 30) -> requests.Response:
    """POST with automatic retry on 429, honouring the API's retryDelay."""
    for attempt in range(max_retries):
        response = requests.post(url, json=payload, timeout=timeout)
        if response.status_code != 429:
            return response
        delay = _get_retry_delay(response)
        logger.warning(f"Gemini 429 — retrying in {delay:.0f}s (attempt {attempt + 1}/{max_retries})")
        time.sleep(delay)
    return response  # return the last 429 response if all retries exhausted


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def call_gemini(user_message: str, history: list, facts: list) -> str:
    """
    Call Gemini with a system instruction, conversation history, and memory facts.

    Strategy:
    1. Try with ``systemInstruction`` (v1beta standard).
    2. If the API rejects ``systemInstruction`` (400 + field error), automatically
       fall back to prepending the system text to the first user message so the
       call still succeeds on older/restricted model versions.
    """
    if not API_KEY:
        logger.error("GEMINI_API_KEY is not set in .env")
        return "⚠️ API key not configured. Please set GEMINI_API_KEY in your .env file."

    system_text = _build_system_text(facts)
    contents = _build_contents(history, user_message)
    model = _get_model_name()
    url = f"{API_ENDPOINT}/{model}:generateContent?key={API_KEY}"
    gen_config = {"temperature": 0.7, "topP": 0.9, "maxOutputTokens": 1024}

    # ── Attempt 1: systemInstruction field ──────────────────────────────────
    payload = {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": contents,
        "generationConfig": gen_config,
    }

    try:
        response = _post_with_retry(url, payload)

        # If the model doesn't support systemInstruction, fall back silently
        if response.status_code == 400:
            err_msg = _get_error_message(response)
            if "systemInstruction" in err_msg or "Unknown name" in err_msg:
                logger.warning("systemInstruction rejected; retrying with inline system prompt")
                return _call_gemini_inline(url, system_text, contents, gen_config)
            # Other 400 error — log and surface it
            logger.error(f"Gemini 400 error: {err_msg}")
            return f"⚠️ Gemini error: {err_msg}"

        response.raise_for_status()
        result = response.json()
        text = _parse_response(result)
        if text:
            return text

        logger.warning("Gemini returned an empty/unexpected response structure")
        return "Sorry, I couldn't generate a response. Please try again."

    except requests.exceptions.HTTPError as e:
        err_msg = _get_error_message(e.response)
        logger.error(f"Gemini HTTP {e.response.status_code}: {err_msg}")
        # Surface meaningful errors directly to the user
        return f"⚠️ Gemini error ({e.response.status_code}): {err_msg}"
    except requests.exceptions.ConnectionError:
        logger.error("Gemini: connection error — check internet connectivity")
        return "⚠️ Could not reach the Gemini API. Please check your internet connection."
    except requests.exceptions.Timeout:
        logger.error("Gemini: request timed out")
        return "⚠️ The request to Gemini timed out. Please try again."
    except Exception as e:
        logger.error(f"Unexpected error calling Gemini: {type(e).__name__}: {e}")
        return "⚠️ An unexpected error occurred. Please try again."


def _call_gemini_inline(url: str, system_text: str, contents: list, gen_config: dict) -> str:
    """
    Fallback: prepend the system text to the first user message instead of
    using the ``systemInstruction`` field.
    """
    # Deep-copy contents so we don't mutate the original list
    inline_contents = [dict(c) for c in contents]
    first_text = inline_contents[0]["parts"][0]["text"]
    inline_contents[0] = {
        "role": "user",
        "parts": [{"text": f"{system_text}\n\n---\n\n{first_text}"}],
    }

    payload = {"contents": inline_contents, "generationConfig": gen_config}

    try:
        response = _post_with_retry(url, payload)
        response.raise_for_status()
        result = response.json()
        text = _parse_response(result)
        if text:
            return text
        return "Sorry, I couldn't generate a response. Please try again."
    except requests.exceptions.HTTPError as e:
        err_msg = _get_error_message(e.response)
        logger.error(f"Gemini inline fallback HTTP {e.response.status_code}: {err_msg}")
        return f"⚠️ Gemini error ({e.response.status_code}): {err_msg}"
    except Exception as e:
        logger.error(f"Gemini inline fallback error: {type(e).__name__}: {e}")
        return "⚠️ An unexpected error occurred. Please try again."
