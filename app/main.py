"""
main.py
=======
The conductor. Run this once per day (locally or via GitHub Actions). It:

  1. Scrapes fresh items from YouTube, the blogs in RSS_FEEDS, and Anthropic.
  2. Stores new ones in Postgres (skipping duplicate URLs).
  3. Scores every new item 0-10 in a few batched AI calls (Curator agent).
  4. Summarises only the items good enough to email (Digest agent).
  5. Emails you a digest of the best ones (or writes a preview file).
     You get an email every day: on a quiet day it holds the best few items
     anyway, and with no news at all it's a short "quiet day" note.

This order keeps a normal day to roughly 10 AI calls, under the free tier's
20-per-day limit.

Usage:
    python -m app.main            # scrape, score, summarise, and SEND the email
    python -m app.main --dry-run  # same, but write digest_preview.html instead
    python -m app.main --force    # send even if today's email already went out
"""

import argparse
from datetime import datetime, timedelta, timezone

import app.agents as agents
from app.agents import DailyQuotaExceeded, curator_agent, digest_agent, email_agent
from app.config import (
    CURATOR_BATCH_SIZE,
    MIN_RELEVANCE,
    QUIET_DAY_ITEMS,
    TOP_N_ITEMS,
    check_required_settings,
)
from app.database import (
    digest_sent_on,
    get_articles_needing_score,
    get_articles_needing_summary,
    get_feedback_examples,
    get_top_unsent,
    init_db,
    mark_emailed,
    record_digest_sent,
    save_article,
    save_score,
    save_summary,
)
from app.emailer import build_html, send_email, write_preview
from app.scrapers import scrape_all

# The digest is "for" a day in India time (IST = UTC + 5:30).
IST = timezone(timedelta(hours=5, minutes=30))


def today_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


# Used if we can't ask the AI for a subject/intro (e.g. out of daily quota).
PLAIN_EMAIL_TEXT = {
    "subject": "Your Daily AI News Digest",
    "intro": "Here are today's top AI stories, hand-picked for you.",
}

# Used on a quiet day: nothing scored MIN_RELEVANCE+, so we send the best of
# what there was, and say so honestly.
QUIET_DAY_TEXT = {
    "subject": "Your Daily AI News Digest (quiet day)",
    "intro": (
        "A quiet day in AI news: nothing scored high for your interests, "
        "so here are the best of today's items anyway."
    ),
}

# Used when news came in but the AI (Gemini) was down, so nothing could be
# scored. The items are kept and scored on the next run.
AI_DOWN_TEXT = {
    "subject": "Your Daily AI News Digest: delayed today",
    "intro": (
        "New AI stories came in today, but the AI service that ranks them was "
        "unavailable. They're saved and will be in tomorrow's digest."
    ),
}

# Used when there was no new AI news at all since yesterday.
NO_NEWS_TEXT = {
    "subject": "Your Daily AI News Digest: no new stories today",
    "intro": (
        "No new AI news came in from your sources in the last day. "
        "Your digest will be back tomorrow morning."
    ),
}


def score_new_items() -> bool:
    """Step 3: score every unscored item, CURATOR_BATCH_SIZE items per AI call.

    Returns False if we ran out of daily AI quota (so later steps can skip
    their AI calls too), True otherwise.
    """
    to_score = get_articles_needing_score()
    print(f"Scoring {len(to_score)} items ({CURATOR_BATCH_SIZE} per AI call)...")
    # Your 👍/👎 votes from the dashboard, used as examples of your taste.
    liked, disliked = get_feedback_examples()
    if liked or disliked:
        print(f"  (using your feedback: {len(liked)} liked, {len(disliked)} disliked)")

    for start in range(0, len(to_score), CURATOR_BATCH_SIZE):
        batch = to_score[start : start + CURATOR_BATCH_SIZE]
        try:
            scores = curator_agent(
                [{"id": a.id, "title": a.title, "content_md": a.content_md} for a in batch],
                liked=liked,
                disliked=disliked,
            )
        except DailyQuotaExceeded:
            print("  ! Gemini daily limit reached. Unscored items wait for the next run.")
            return False

        for article in batch:
            if article.id not in scores:
                # The AI skipped it or the call failed. Leave it unscored so
                # it's retried next run (instead of pretending it scored 0).
                print(f"  ? {article.title[:60]} - not scored, will retry next run")
                continue
            score, reason = scores[article.id]
            save_score(article.id, score, reason)
            print(f"  {score:>4.0f}/10  {article.title[:60]}")
            if reason:
                print(f"           {reason}")
    return True


def summarise_top_items(min_relevance: float, limit: int, since=None) -> bool:
    """Step 4: summarise the best items (only as many as fit in one email).

    Returns False if we ran out of daily AI quota, True otherwise.
    """
    to_summarise = get_articles_needing_summary(min_relevance, limit, since=since)
    print(f"Summarising {len(to_summarise)} items that scored {min_relevance:.0f}+...")

    for article in to_summarise:
        try:
            summary = digest_agent(article.title, article.content_md)
        except DailyQuotaExceeded:
            print("  ! Gemini daily limit reached. Remaining summaries wait for the next run.")
            return False
        if summary is None:
            print(f"  ? {article.title[:60]} - summary failed, will retry next run")
            continue
        save_summary(article.id, summary)
        print(f"  ✓ {article.title[:60]}")
    return True


def short_excerpt(text: str | None, max_chars: int = 300) -> str:
    """A plain-text taste of the article, used when the AI summary failed."""
    if not text:
        return ""
    # Drop markdown symbols and squash whitespace so it reads cleanly.
    plain = " ".join(text.replace("#", " ").replace("*", " ").split())
    if len(plain) <= max_chars:
        return plain
    return plain[:max_chars].rsplit(" ", 1)[0] + "…"


def print_usage() -> None:
    """Show how many AI requests this run used (free tier: ~20 per day)."""
    print(f"AI usage this run: {agents.calls_made} successful requests", end="")
    if agents.failed_attempts:
        print(f", plus {agents.failed_attempts} failed attempts that were retried", end="")
    print(".")


def run(dry_run: bool, force: bool = False) -> None:
    # --- Step 0: fail early if a required setting is missing -----------------
    problems = check_required_settings(sending_email=not dry_run)
    if problems:
        print("Cannot start — please fix these settings:")
        for p in problems:
            print(f"  - {p}")
        return

    # --- Step 1: make sure the database table exists -------------------------
    print("Preparing database...")
    init_db()

    # --- Once per day: if today's email already went out, stop here --------
    # (Two timers can start this job; see digest_log in database.py.)
    # Use --force to send anyway, e.g. for a manual test.
    if not dry_run and not force and digest_sent_on(today_ist()):
        print(f"Today's digest ({today_ist()}) was already sent. Nothing to do.")
        return

    # --- Step 2: scrape fresh items and store the new ones -------------------
    print("Scraping sources...")
    scraped = scrape_all()
    print(f"  Found {len(scraped)} recent items across all sources.")

    new_count = 0
    for item in scraped:
        if save_article(item) is not None:
            new_count += 1
    print(f"  Stored {new_count} new items (the rest were duplicates).")

    # --- Steps 3 + 4: score everything, then summarise the keepers -----------
    # If we run out of daily quota, we skip the remaining AI steps but still
    # email anything that is already fully ready.
    quota_left = score_new_items()
    if quota_left:
        quota_left = summarise_top_items(MIN_RELEVANCE, TOP_N_ITEMS)

    # --- Step 5: pick the top items (scored MIN_RELEVANCE+ and summarised) ---
    top = get_top_unsent(limit=TOP_N_ITEMS, min_relevance=MIN_RELEVANCE)
    email_text = PLAIN_EMAIL_TEXT
    use_ai_for_text = True

    if not top:
        # A quiet day: nothing scored MIN_RELEVANCE+. You still get an email,
        # with the best few items from THIS run (stored in the last 20 hours),
        # whatever their score, so old low scorers never come back.
        print(f"Nothing scored {MIN_RELEVANCE}/10 or higher today. "
              f"Sending the best {QUIET_DAY_ITEMS} of today's items instead.")
        since = datetime.now(timezone.utc) - timedelta(hours=20)
        if quota_left:
            quota_left = summarise_top_items(0, QUIET_DAY_ITEMS, since=since)
        top = get_top_unsent(limit=QUIET_DAY_ITEMS, min_relevance=0, since=since)
        email_text = QUIET_DAY_TEXT
        use_ai_for_text = False  # the honest "quiet day" wording is better

    if not top and get_articles_needing_score():
        print("News came in, but the AI couldn't score it. Sending a 'delayed' note.")
        email_text = AI_DOWN_TEXT
        use_ai_for_text = False
    elif not top:
        print("No new AI news at all today. Sending a short 'quiet day' note.")
        email_text = NO_NEWS_TEXT
        use_ai_for_text = False

    # Convert ORM objects to simple dicts for the email agent/builder.
    top_dicts = [
        {
            "title": a.title,
            # If the AI summary failed (e.g. Gemini was down), show the
            # start of the article instead, so the item still makes sense.
            "summary": a.summary or short_excerpt(a.content_md),
            "source": a.source,
            "url": a.url,
            "relevance": a.relevance,
            "reason": a.reason or "",
        }
        for a in top
    ]

    # --- Step 6: write the subject + intro, then send or preview ------------
    meta = email_text
    if top and use_ai_for_text and quota_left:
        print("Writing the email subject and intro...")
        try:
            meta = email_agent(top_dicts)
        except DailyQuotaExceeded:
            pass  # still send the digest, just with the plain subject/intro
    html = build_html(meta["subject"], meta["intro"], top_dicts)

    if dry_run:
        write_preview(meta["subject"], html)
    else:
        send_email(meta["subject"], html)
        # Only mark as emailed after a successful send.
        if top:
            mark_emailed([a.id for a in top])
        record_digest_sent(today_ist())

    print_usage()
    print("All done! ✨")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI News Aggregator")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write digest_preview.html instead of sending an email.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Send even if today's digest was already sent (for testing).",
    )
    args = parser.parse_args()
    run(dry_run=args.dry_run, force=args.force)


if __name__ == "__main__":
    main()
