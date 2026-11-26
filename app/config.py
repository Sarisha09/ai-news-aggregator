"""
config.py
=========
Central place for ALL settings. Nothing secret lives here — secrets
(API keys, passwords) are read from environment variables (.env locally,
GitHub Secrets in the cloud).

As a beginner, this is the one file you'll edit most:
  - Add/remove YouTube channels
  - Tweak your interests (USER_PROFILE)
  - Change how many items go in the email
"""

import os

from dotenv import load_dotenv

# Load variables from a local .env file (if it exists) into os.environ.
# On GitHub Actions there is no .env file; the values come from Secrets,
# so this line simply does nothing there. Both cases "just work".
load_dotenv()


# ---------------------------------------------------------------------------
# 1) SECRETS (read from environment — never hard-code these)
# ---------------------------------------------------------------------------

# Google Gemini API key (free tier). Get one at https://aistudio.google.com/apikey
LLM_API_KEY = os.getenv("LLM_API_KEY", "")

# PostgreSQL connection string, e.g.
#   postgresql+psycopg://user:password@host:5432/dbname
# Locally this points at the Docker Postgres (see docker-compose.yml).
# In the cloud this is your Neon connection string.
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/ainews",
).strip()

# Neon (and most hosts) give URLs starting with "postgresql://" or
# "postgres://". SQLAlchemy needs to be told which driver to use, so we turn
# that into "postgresql+psycopg://". This means you can paste Neon's
# connection string exactly as Neon shows it.
for _prefix in ("postgresql://", "postgres://"):
    if DATABASE_URL.startswith(_prefix):
        DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len(_prefix):]
        break

# Gmail settings for sending the email digest.
SMTP_USER = os.getenv("SMTP_USER", "")        # your_gmail@gmail.com
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")  # a Gmail *App Password* (16 chars)
EMAIL_TO = os.getenv("EMAIL_TO", "")          # where to send the digest

# Optional password for the web dashboard (dashboard.py). Leave it empty on
# your own computer; SET it when you put the dashboard online, or anyone who
# finds the link could see your news and change your votes.
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")


# ---------------------------------------------------------------------------
# 2) LLM (Large Language Model) settings
# ---------------------------------------------------------------------------

# We use the OpenAI Python SDK, but point it at Google Gemini's
# FREE OpenAI-compatible endpoint. Same code, different URL + key.
LLM_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Note: gemini-2.5-flash was retired for new users, so we use 3.5-flash.
# If Google retires this one too, you'll see a 404 in the logs whose message
# names the replacement model. Just change this line.
LLM_MODEL = "gemini-3.5-flash"

# Free tiers are rate-limited. We pause between calls and retry on errors.
LLM_PAUSE_SECONDS = 4     # wait this long between model calls
LLM_MAX_RETRIES = 5       # how many times to retry a single call on a 429

# The free tier allows only ~20 AI requests PER DAY. To stay under it, the
# Curator agent scores this many items in ONE request. A normal day then uses
# about 10 requests: 1-2 to score, up to 8 summaries, and 1 for the email.
CURATOR_BATCH_SIZE = 15


# ---------------------------------------------------------------------------
# 3) SOURCES to scrape
# ---------------------------------------------------------------------------

# YouTube channels, by channel ID. We read each channel's public RSS feed:
#   https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID
# To find a channel ID: open the channel, View Source, search "channel_id",
# or use a site like https://commentpicker.com/youtube-channel-id.php
#
# Edit this list to taste. All of these were checked and post regularly.
YOUTUBE_CHANNELS = [
    "UCn8ujwUInbJkBhffxqAPBVQ",  # Dave Ebbelaar: hands-on AI engineering projects
    "UC55ODQSvARtgSyc8ThfiepQ",  # Sam Witteveen: LLM/agent tutorials with code
    "UCawZsQWqfGSbCI5yjkdVkTA",  # Matthew Berman: new models and AI tools, tested
    "UCNJ1Ymd5yFuUPtn21xtRbbw",  # AI Explained: careful breakdowns of big releases
    "UCbfYPyITQ-7l4upoX8nvctg",  # Two Minute Papers: short research highlights
    # Big podcasts. Most episodes aren't about AI, so they'll usually score
    # low and stay out of the email; the AI-related episodes will get in.
    "UCzwCEE_PchiBULMnAJqhGVg",  # Raj Shamani (Figuring Out podcast)
    "UCzQUP1qoWDoEbmsQxvdjxgQ",  # Joe Rogan (PowerfulJRE)
    "UC2D2CMWXMOVWx7giW1n3LIg",  # Andrew Huberman (Huberman Lab)
]

# Blogs with RSS feeds we can read directly (no scraping needed).
# The name on the left is what shows on the email card.
# To add a blog: find its RSS/Atom feed URL and add a line here.
RSS_FEEDS = {
    "openai": "https://openai.com/news/rss.xml",
    "deepmind": "https://deepmind.google/blog/rss.xml",
    "huggingface": "https://huggingface.co/blog/feed.xml",
    "simonwillison": "https://simonwillison.net/atom/entries/",  # practical LLM experiments
    "googledev": "https://blog.google/technology/developers/rss/",  # Gemini API features
    "langchain": "https://www.langchain.com/blog/rss.xml",  # agent/RAG tutorials
    "latentspace": "https://www.latent.space/feed",  # practical AI engineering
    # Hacker News: only AI stories with 100+ points (the most-discussed ones)
    "hackernews": "https://hnrss.org/newest?points=100&q=AI+OR+LLM+OR+GPT+OR+Claude+OR+Gemini+OR+OpenAI+OR+Anthropic",
}

# Anthropic has no official RSS, so we scrape the news listing page for links.
ANTHROPIC_NEWS_URL = "https://www.anthropic.com/news"

# Only keep items published within this many hours of "now".
LOOKBACK_HOURS = 24


# ---------------------------------------------------------------------------
# 4) YOUR INTERESTS — the Curator agent scores each item against this
# ---------------------------------------------------------------------------

# Describe who you are and what you care about. The more specific you are,
# the better the 0-10 relevance scores will match what you'd actually read.
#
# Tip: concrete examples ("I'd LOVE a post like...") help the AI much more
# than vague words like "interesting". Edit this as your interests change.
USER_PROFILE = """
I'm a beginner Python developer learning to build AI applications.
I use: Python, the OpenAI Python SDK, Google Gemini (free tier), PostgreSQL,
GitHub Actions, and VS Code. I learn best by building small projects.

SCORE 8-10 (must-read):
- Step-by-step tutorials or projects I could build this week in Python
  (e.g. "build a RAG chatbot", "create an AI agent with tool calling")
- New models or API features I can use right away, especially free or cheap
  ones (e.g. a new Gemini/OpenAI/Claude model, price drops, new SDK features)
- Practical tips on prompting, structured JSON output, agents, RAG,
  embeddings, or automating tasks with LLMs

SCORE 4-7 (worth a look):
- Big launches from OpenAI, Anthropic, Google, or Hugging Face, even if not
  hands-on, because they change what's possible
- New open-source tools, libraries, or models I could try locally
- I ALSO enjoy non-AI podcast episodes (Raj Shamani, Joe Rogan, Andrew
  Huberman): business and startups, careers, money, health and fitness,
  science, productivity, self-improvement, and interesting guests.
  Score these 5-7 even when they have nothing to do with AI.

SCORE 0-3 (skip):
- Dry company news articles: IPOs, funding rounds, stock prices,
  partnerships, hiring (this does NOT apply to the podcasts above)
- Policy, legal, and government announcements
- Heavy academic research with no code or practical takeaway
- Crypto, trading bots, marketing/SEO hacks
"""


# ---------------------------------------------------------------------------
# 5) EMAIL / DIGEST settings
# ---------------------------------------------------------------------------

# How many of the top-scoring items to include in the email.
TOP_N_ITEMS = 8

# Items scoring at least this much (0-10) count as "worth reading".
MIN_RELEVANCE = 5

# You get an email EVERY day. On a quiet day where nothing scores
# MIN_RELEVANCE+, the email still comes, with the best few of today's items
# (up to this many), whatever their score. If there was no new AI news at
# all, you get a short "quiet day" note instead.
QUIET_DAY_ITEMS = 3

# File written instead of sending, when you run with --dry-run.
DRY_RUN_OUTPUT_FILE = "digest_preview.html"


# ---------------------------------------------------------------------------
# 6) A tiny helper so main.py can fail early with a friendly message
#    if something important is missing.
# ---------------------------------------------------------------------------

def check_required_settings(sending_email: bool) -> list[str]:
    """Return a list of human-readable problems. Empty list = all good."""
    problems = []
    if not LLM_API_KEY:
        problems.append("LLM_API_KEY is not set (get one from Google AI Studio).")
    if not DATABASE_URL:
        problems.append("DATABASE_URL is not set.")
    # We only need email settings when we're actually sending (not --dry-run).
    if sending_email:
        if not SMTP_USER:
            problems.append("SMTP_USER is not set (your Gmail address).")
        if not SMTP_PASSWORD:
            problems.append("SMTP_PASSWORD is not set (Gmail App Password).")
        if not EMAIL_TO:
            problems.append("EMAIL_TO is not set (where to send the digest).")
    return problems
