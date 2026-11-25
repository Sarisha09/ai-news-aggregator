"""
scrapers.py
===========
Collects fresh news items from three places:

  1. YouTube  — each channel's RSS feed gives new videos; we then grab the
                transcript with youtube-transcript-api.
  2. Blogs    — normal RSS feeds (OpenAI, DeepMind, Hugging Face, ...),
                listed in RSS_FEEDS in config.py.
  3. Anthropic — no RSS, so we scrape the /news page for article links and
                clean each page to markdown with trafilatura.

Every scraper returns a list of plain dicts shaped like:
    {
      "url": str,
      "source": "youtube" | "openai" | "anthropic",
      "title": str,
      "published_at": datetime (timezone-aware, UTC),
      "content_md": str,
    }

We only keep items published within LOOKBACK_HOURS.
"""

from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser          # parses RSS/Atom feeds
import requests            # fetches web pages
import trafilatura         # turns a messy HTML page into clean markdown
from bs4 import BeautifulSoup  # finds links on the Anthropic news page

from app.config import (
    ANTHROPIC_NEWS_URL,
    LOOKBACK_HOURS,
    RSS_FEEDS,
    YOUTUBE_CHANNELS,
)

# A browser-like header so sites don't reject our request as a bot.
HEADERS = {"User-Agent": "Mozilla/5.0 (AI-News-Aggregator; +https://example.com)"}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _is_recent(published: datetime) -> bool:
    """True if 'published' is within the last LOOKBACK_HOURS."""
    cutoff = _now_utc() - timedelta(hours=LOOKBACK_HOURS)
    return published >= cutoff


def _struct_time_to_utc(struct_time) -> datetime | None:
    """feedparser gives dates as time.struct_time (in UTC). Convert to datetime."""
    if struct_time is None:
        return None
    # time.struct_time has year, month, day, hour, min, sec at indexes 0-5.
    return datetime(*struct_time[:6], tzinfo=timezone.utc)


def _fetch_feed(url: str):
    """Fetch an RSS/Atom feed and parse it.

    We download with `requests` using a browser-like User-Agent FIRST, then
    hand the bytes to feedparser. This matters: some sites (OpenAI, YouTube)
    reject feedparser's default user-agent and return an empty response, which
    would silently give us zero items. Fetching ourselves avoids that.
    """
    try:
        response = requests.get(url, headers=HEADERS, timeout=30)
        response.raise_for_status()
        return feedparser.parse(response.content)
    except Exception as exc:
        print(f"  ! Could not fetch feed {url}: {exc}")
        # Fall back to letting feedparser try the URL directly.
        return feedparser.parse(url)


def _clean_to_markdown(url: str) -> str:
    """Download a page and extract the main content as markdown. '' on failure."""
    try:
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return ""
        text = trafilatura.extract(
            downloaded,
            output_format="markdown",
            include_links=False,
            favor_recall=True,
        )
        return text or ""
    except Exception as exc:  # never let one bad page crash the whole run
        print(f"  ! Could not clean {url}: {exc}")
        return ""


# ---------------------------------------------------------------------------
# 1) YouTube
# ---------------------------------------------------------------------------

def scrape_youtube() -> list[dict]:
    """New videos from each configured channel, with transcripts as content."""
    # Imported here so the whole app still runs if this one library is missing.
    from youtube_transcript_api import YouTubeTranscriptApi

    items: list[dict] = []

    for channel_id in YOUTUBE_CHANNELS:
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
        print(f"  YouTube: reading {channel_id}")
        feed = _fetch_feed(feed_url)

        for entry in feed.entries:
            published = _struct_time_to_utc(entry.get("published_parsed"))
            if published is None or not _is_recent(published):
                continue  # too old (or no date) — skip

            video_id = entry.get("yt_videoid") or entry.get("id", "").split(":")[-1]
            transcript_text = _get_transcript(YouTubeTranscriptApi, video_id)
            # The video's description (from the RSS feed). YouTube often blocks
            # transcript requests from cloud servers like GitHub Actions, so
            # this is our backup: it usually lists the video's topics.
            description = entry.get("summary", "")

            items.append(
                {
                    "url": entry.link,
                    "source": "youtube",
                    "title": entry.title,
                    "published_at": published,
                    # Best: the transcript. Backup: the description.
                    # Last resort: just the title.
                    "content_md": transcript_text or description or entry.title,
                }
            )

    return items


def _get_transcript(api, video_id: str) -> str:
    """Fetch a video transcript as one block of text. '' if none is available."""
    try:
        # Newer youtube-transcript-api (v1.x) uses an instance .fetch(); older
        # versions use a classmethod .get_transcript(). Support both.
        if hasattr(api, "fetch"):
            fetched = api().fetch(video_id)
            pieces = [snippet.text for snippet in fetched]
        else:
            fetched = api.get_transcript(video_id)
            pieces = [snippet["text"] for snippet in fetched]
        return " ".join(pieces)
    except Exception as exc:
        # The library's error messages are long; the first line is enough.
        first_line = next((ln for ln in str(exc).splitlines() if ln.strip()), "")
        print(f"  ! No transcript for video {video_id} ({type(exc).__name__}): {first_line[:120]}")
        return ""


# ---------------------------------------------------------------------------
# 2) Blogs with RSS feeds (OpenAI, DeepMind, Hugging Face, ...)
# ---------------------------------------------------------------------------

def scrape_rss_feeds() -> list[dict]:
    """Recent posts from every blog listed in RSS_FEEDS (config.py)."""
    items: list[dict] = []

    for source_name, feed_url in RSS_FEEDS.items():
        print(f"  {source_name}: reading RSS feed")
        feed = _fetch_feed(feed_url)

        for entry in feed.entries:
            published = _struct_time_to_utc(
                entry.get("published_parsed") or entry.get("updated_parsed")
            )
            if published is None or not _is_recent(published):
                continue

            items.append(
                {
                    "url": entry.link,
                    "source": source_name,
                    "title": entry.title,
                    "published_at": published,
                    "content_md": _clean_to_markdown(entry.link),
                }
            )

    return items


# ---------------------------------------------------------------------------
# 3) Anthropic (scrape links, no RSS)
# ---------------------------------------------------------------------------

def scrape_anthropic() -> list[dict]:
    """
    Anthropic has no RSS feed, so we:
      1. Load the /news page and collect links to individual posts.
      2. Skip category pages (/news/product, /news/policy, ...).
      3. Open each post, read its real publish date from the page's
         metadata, and keep it only if it's recent.
      4. Clean the recent posts to markdown.
    """
    print("  Anthropic: scraping news page")
    items: list[dict] = []

    try:
        response = requests.get(ANTHROPIC_NEWS_URL, headers=HEADERS, timeout=30)
        response.raise_for_status()
    except Exception as exc:
        print(f"  ! Could not load Anthropic news page: {exc}")
        return items

    soup = BeautifulSoup(response.text, "html.parser")

    # Anthropic dates posts by DAY only (no time). So instead of "within the
    # last 24 hours" we keep posts dated on or after the cutoff's calendar day.
    # This may re-see yesterday's post the next day, but the database skips
    # duplicate URLs, so it's never emailed twice.
    cutoff_day = (_now_utc() - timedelta(hours=LOOKBACK_HOURS)).date()

    seen_urls: set[str] = set()
    for link in soup.find_all("a", href=True):
        href = link["href"]
        # We only want links like /news/<slug>
        if not href.startswith("/news/") or href.rstrip("/") == "/news":
            continue

        slug = href.rstrip("/").rsplit("/", 1)[-1]
        # Category pages have one-word slugs (announcements, product, policy,
        # security...). Real posts have multi-word slugs with hyphens.
        if "-" not in slug:
            continue

        full_url = urljoin(ANTHROPIC_NEWS_URL, href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        item = _anthropic_post(full_url, cutoff_day)
        if item is not None:
            items.append(item)

    return items


def _anthropic_post(url: str, cutoff_day) -> dict | None:
    """Fetch one Anthropic post. Returns an item dict, or None if it's too old
    (or we couldn't read its date)."""
    try:
        html = trafilatura.fetch_url(url)
        if not html:
            return None
        meta = trafilatura.extract_metadata(html)
    except Exception as exc:
        print(f"  ! Could not read {url}: {exc}")
        return None

    # meta.date looks like "2026-10-26". No date = we can't tell if it's new.
    if meta is None or not meta.date:
        print(f"  ! No publish date found for {url}, skipping")
        return None
    published = datetime.strptime(meta.date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if published.date() < cutoff_day:
        return None  # too old

    content = trafilatura.extract(
        html, output_format="markdown", include_links=False, favor_recall=True
    )
    return {
        "url": url,
        "source": "anthropic",
        # The page's own title is more reliable than the link text
        # (some links are just an image with no text).
        "title": (meta.title or url.rsplit("/", 1)[-1].replace("-", " "))[:500],
        "published_at": published,
        "content_md": content or "",
    }


# ---------------------------------------------------------------------------
# Public entry point used by main.py
# ---------------------------------------------------------------------------

def scrape_all() -> list[dict]:
    """Run every scraper and return the combined list of fresh items."""
    all_items: list[dict] = []
    for scraper in (scrape_youtube, scrape_rss_feeds, scrape_anthropic):
        try:
            all_items.extend(scraper())
        except Exception as exc:
            # One failing source should never stop the others.
            print(f"  ! Scraper {scraper.__name__} failed: {exc}")
    return all_items
