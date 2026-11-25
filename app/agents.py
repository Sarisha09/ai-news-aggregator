"""
agents.py
=========
Three small "AI agents" that call a language model. We use the OpenAI Python
SDK, but point it at Google Gemini's FREE OpenAI-compatible endpoint, so the
same familiar code talks to Gemini.

  1. curator_agent — score MANY items 0-10 at once against your interests.
  2. digest_agent  — write a 2-3 sentence summary of ONE item.
  3. email_agent   — write a subject line + friendly intro for the top items.

Why this order? The free tier only allows ~20 AI requests PER DAY. So we:
  - score everything in a few batched calls (e.g. 15 items per call), then
  - summarise only the items that scored high enough to be emailed.
A typical day uses about 10 calls instead of 20-40.

Every model call asks for JSON back (easy + reliable to parse), pauses between
calls, and retries automatically on temporary errors and per-minute limits.
"""

import json
import time

from openai import OpenAI

from app.config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MAX_RETRIES,
    LLM_MODEL,
    LLM_PAUSE_SECONDS,
    USER_PROFILE,
)

# We build the client *lazily* (only when first needed) and cache it here.
# Why: the newer OpenAI SDK errors the moment you create a client without a
# key. Building it lazily lets main.py show its friendly "please set LLM_API_KEY"
# message instead of a scary traceback at import time.
_client: OpenAI | None = None

# Counters shown at the end of each run, so you can see how much of the
# daily free quota a run used:
#   calls_made      = requests the AI answered successfully
#   failed_attempts = requests that failed (e.g. "503 busy") and were retried
calls_made = 0
failed_attempts = 0


def _get_client() -> OpenAI:
    """Create the LLM client on first use and reuse it afterwards.

    Thanks to base_url, this "OpenAI" client actually talks to Gemini.
    """
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=LLM_API_KEY,
            base_url=LLM_BASE_URL,
            timeout=60,     # give up on one request after 60s (default is 10 min!)
            max_retries=0,  # our own loop in _ask_llm_json handles retries
        )
    return _client


# ---------------------------------------------------------------------------
# The core helper: send a prompt, get JSON back, with pauses + retries.
# ---------------------------------------------------------------------------

class DailyQuotaExceeded(Exception):
    """Raised when the free tier's requests-PER-DAY limit is used up.

    Retrying is pointless (it resets tomorrow), so main.py catches this,
    stops calling the AI, and leaves the remaining items for the next run.
    """


def _is_daily_quota_error(exc: Exception) -> bool:
    """True if this error is Gemini's 'requests per day' limit (not per-minute)."""
    details = f"{exc} {getattr(exc, 'body', '')}"
    return "429" in details and ("PerDay" in details or "per day" in details)


def _ask_llm_json(system_prompt: str, user_prompt: str) -> dict:
    """
    Call the model and parse its reply as JSON (a Python dict).

    - Always pauses LLM_PAUSE_SECONDS first, to stay under per-minute limits.
    - Retries up to LLM_MAX_RETRIES times, waiting longer each time, if we
      hit a per-minute rate limit or a temporary error.
    - Raises DailyQuotaExceeded right away if the daily limit is used up.
    - Returns {} if everything failed, so callers can handle it gracefully.
    """
    global calls_made, failed_attempts
    for attempt in range(1, LLM_MAX_RETRIES + 1):
        # Be polite to the free tier: wait before every call.
        time.sleep(LLM_PAUSE_SECONDS)
        try:
            response = _get_client().chat.completions.create(
                model=LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                # Ask the model to reply with pure JSON.
                response_format={"type": "json_object"},
                temperature=0.3,
            )
            calls_made += 1
            content = response.choices[0].message.content
            return json.loads(content)

        except Exception as exc:
            if _is_daily_quota_error(exc):
                raise DailyQuotaExceeded(
                    "Gemini free-tier daily request limit reached"
                ) from exc
            # Per-minute "429" or a temporary error: back off and try again.
            failed_attempts += 1
            wait = LLM_PAUSE_SECONDS * attempt * 2
            print(
                f"  ! LLM call failed (attempt {attempt}/{LLM_MAX_RETRIES}): {exc}"
                f"\n    retrying in {wait}s..."
            )
            time.sleep(wait)

    print("  ! LLM call gave up after all retries.")
    return {}


def _trim(text: str, max_chars: int) -> str:
    """Keep prompts small (and fast) by capping very long content."""
    text = text or ""
    return text[:max_chars]


# ---------------------------------------------------------------------------
# 1) Curator agent — score a BATCH of items 0-10 for THIS user, in one call.
# ---------------------------------------------------------------------------

def curator_agent(
    items: list[dict],
    liked: list[str] | None = None,
    disliked: list[str] | None = None,
) -> dict[int, tuple[float, str]]:
    """
    Score several items in ONE AI call.

    'items' is a list of {"id", "title", "content_md"}. To keep the prompt
    small we only send the title + the first ~800 characters of each item;
    that's plenty to judge relevance.

    'liked' / 'disliked' are titles you voted 👍 / 👎 in the web dashboard.
    They teach the AI your real taste, on top of USER_PROFILE.

    Returns {id: (score 0-10, one-sentence reason you'd care)}.
    Items the AI skipped are simply missing, so they get retried next run.
    """
    # Build a numbered list the model can refer to by id.
    blocks = []
    for it in items:
        blocks.append(
            f"[id={it['id']}]\nTITLE: {it['title']}\n"
            f"EXCERPT: {_trim(it['content_md'], 800)}"
        )
    items_text = "\n\n---\n\n".join(blocks)

    # Your past votes, if any, as concrete examples of your taste.
    taste = ""
    if liked:
        taste += "\nThe reader LIKED these past items (score similar ones higher):\n"
        taste += "\n".join(f"- {t}" for t in liked) + "\n"
    if disliked:
        taste += "\nThe reader DISLIKED these past items (score similar ones lower):\n"
        taste += "\n".join(f"- {t}" for t in disliked) + "\n"

    system = (
        "You rate how relevant news items are to a specific reader, from 0 "
        "(irrelevant) to 10 (must-read). Use the reader profile below.\n\n"
        f"READER PROFILE:\n{USER_PROFILE}\n{taste}\n"
        "For EVERY item, also write ONE short sentence (max 20 words) telling "
        "the reader why it matters to them, e.g. 'You could use this to add "
        "memory to your chatbot project.' Speak to the reader as 'you'.\n"
        "Reply as JSON: "
        '{"scores": [{"id": <id>, "relevance": <number 0-10>, "reason": "..."}]}'
        " with one entry per item, using the exact ids given."
    )
    result = _ask_llm_json(system, f"ITEMS:\n\n{items_text}")

    scores: dict[int, tuple[float, str]] = {}
    for entry in result.get("scores", []):
        try:
            item_id = int(entry["id"])
            score = float(entry["relevance"])
        except (KeyError, TypeError, ValueError):
            continue  # skip a malformed entry; that item is retried next run
        reason = str(entry.get("reason", "")).strip()
        # Clamp into the valid 0-10 range just in case.
        scores[item_id] = (max(0.0, min(10.0, score)), reason)
    return scores


# ---------------------------------------------------------------------------
# 2) Digest agent — summarise ONE item in 2-3 sentences.
#    Only called for items that scored high enough to be emailed.
# ---------------------------------------------------------------------------

def digest_agent(title: str, content_md: str) -> str | None:
    """Returns the summary, or None if the AI call failed (retry next run)."""
    system = (
        "You are a concise tech news editor. Summarise the given article or "
        "video transcript in 2-3 clear sentences for a busy developer. "
        'Reply as JSON: {"summary": "..."}.'
    )
    user = f"TITLE:\n{title}\n\nCONTENT:\n{_trim(content_md, 6000)}"
    result = _ask_llm_json(system, user)
    summary = str(result.get("summary", "")).strip()
    return summary or None


# ---------------------------------------------------------------------------
# 3) Email agent — subject line + friendly intro for the whole digest.
# ---------------------------------------------------------------------------

def email_agent(items: list[dict]) -> dict:
    """
    'items' is a list of {"title", "summary", "source"} for the top picks.
    Returns {"subject": "...", "intro": "..."}.
    """
    # Build a short bullet list for the model to look at.
    lines = [f"- [{it['source']}] {it['title']}: {it['summary']}" for it in items]
    bullet_list = "\n".join(lines)

    system = (
        "You write a short, friendly daily AI-news email. Given today's top "
        "items, produce a punchy subject line and a warm 1-2 sentence intro "
        "that previews the highlights. Keep it upbeat and human.\n"
        'Reply as JSON: {"subject": "...", "intro": "..."}.'
    )
    user = f"TODAY'S TOP ITEMS:\n{bullet_list}"
    result = _ask_llm_json(system, user)

    # Sensible fallbacks so the email always has a subject/intro.
    return {
        "subject": result.get("subject", "Your Daily AI News Digest"),
        "intro": result.get(
            "intro", "Here are today's top AI stories, hand-picked for you."
        ),
    }
