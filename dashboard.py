"""
dashboard.py
============
Your AI News web app, built with Streamlit (web apps in pure Python).

Run it on your computer with:
    streamlit run dashboard.py
Then open the link it prints (usually http://localhost:8501).

What it does:
  - 📰 News: browse EVERY item the pipeline collected (not just the top 8),
    with filters, search, and 👍 / 👎 buttons.
  - 📊 Stats: where your news comes from and how it scores.

Your 👍 / 👎 votes are saved in the database. The next daily run shows them
to the Curator agent as examples of your taste, so scores get better over time.

How Streamlit works (the one thing to know): every time you click anything,
Streamlit re-runs this whole file from top to bottom and redraws the page.
"""

import hmac
import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st

# On Streamlit Community Cloud, your secrets (DATABASE_URL, DASHBOARD_PASSWORD)
# live in st.secrets. Copy them into environment variables BEFORE importing
# app.config, which reads settings from the environment. On your own computer
# there's usually no secrets file, so this does nothing and .env is used.
try:
    for _key, _value in st.secrets.items():
        if isinstance(_value, str):
            os.environ.setdefault(_key, _value)
except Exception:
    pass  # no secrets file: fine when running locally

from app.config import DASHBOARD_PASSWORD, MIN_RELEVANCE
from app.database import get_all_articles, init_db, set_feedback
from app.emailer import SOURCE_LABELS

st.set_page_config(page_title="AI News Dashboard", page_icon="🤖", layout="wide")


# ---------------------------------------------------------------------------
# Optional password (only if DASHBOARD_PASSWORD is set)
# ---------------------------------------------------------------------------

def password_ok() -> bool:
    """Show a password box until the right password is entered."""
    if not DASHBOARD_PASSWORD:
        return True  # no password configured (e.g. on your own computer)
    if st.session_state.get("logged_in"):
        return True
    typed = st.text_input("Password", type="password")
    if typed:
        # compare_digest compares safely (doesn't leak timing information).
        if hmac.compare_digest(typed, DASHBOARD_PASSWORD):
            st.session_state.logged_in = True
            st.rerun()
        else:
            st.error("Wrong password")
    return False


if not password_ok():
    st.stop()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def as_utc(dt: datetime) -> datetime:
    """Some databases return dates without a timezone; treat those as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def md_escape(text: str) -> str:
    """Stop characters like [ ] * _ in titles from being read as formatting."""
    for ch in "\\`*_[]#":
        text = text.replace(ch, "\\" + ch)
    return text


def label(source: str) -> str:
    return SOURCE_LABELS.get(source, source)


# ---------------------------------------------------------------------------
# Load the data
# ---------------------------------------------------------------------------

init_db()  # creates the table / adds new columns if needed
articles = get_all_articles()

st.title("🤖 AI News Dashboard")

if not articles:
    st.info("No news yet. Run the pipeline first:  `python -m app.main --dry-run`")
    st.stop()


# ---------------------------------------------------------------------------
# Sidebar: filters
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("Filters")

    period_options = {"Last 24 hours": 1, "Last 3 days": 3, "Last 7 days": 7,
                      "Last 30 days": 30, "All time": None}
    period = st.selectbox("Published", list(period_options), index=2)

    all_sources = sorted({a.source for a in articles})
    sources = st.multiselect("Sources", all_sources, default=all_sources,
                             format_func=label)

    min_score = st.slider("Minimum score", 0, 10, 0)

    rating = st.radio("Your votes", ["All", "Not rated yet", "👍 Liked", "👎 Disliked"])

    search = st.text_input("Search titles", placeholder="e.g. agent, RAG, Gemini")

    sort_by = st.radio("Sort by", ["Highest score", "Newest"], horizontal=True)

    st.caption(
        f"Items scoring {MIN_RELEVANCE}+ are the ones that go in your email. "
        "Votes are used from the next daily run."
    )


# ---------------------------------------------------------------------------
# Apply the filters (plain Python; a personal app has few enough rows)
# ---------------------------------------------------------------------------

days = period_options[period]
cutoff = datetime.now(timezone.utc) - timedelta(days=days) if days else None

shown = []
for a in articles:
    if cutoff and as_utc(a.published_at) < cutoff:
        continue
    if a.source not in sources:
        continue
    # Unscored items count as -1, so they only appear with "Minimum score" 0.
    if (a.relevance if a.relevance is not None else -1) < min_score and min_score > 0:
        continue
    if rating == "Not rated yet" and a.feedback is not None:
        continue
    if rating == "👍 Liked" and a.feedback != 1:
        continue
    if rating == "👎 Disliked" and a.feedback != -1:
        continue
    if search and search.lower() not in a.title.lower():
        continue
    shown.append(a)

if sort_by == "Highest score":
    shown.sort(key=lambda a: a.relevance if a.relevance is not None else -1, reverse=True)
else:
    shown.sort(key=lambda a: as_utc(a.published_at), reverse=True)


# ---------------------------------------------------------------------------
# Headline numbers
# ---------------------------------------------------------------------------

col1, col2, col3, col4 = st.columns(4)
col1.metric("Items shown", len(shown))
col2.metric(f"Scored {MIN_RELEVANCE}+", sum(1 for a in shown if (a.relevance or 0) >= MIN_RELEVANCE))
col3.metric("Emailed", sum(1 for a in shown if a.emailed_at))
col4.metric("Your votes 👍 / 👎",
            f"{sum(1 for a in articles if a.feedback == 1)} / "
            f"{sum(1 for a in articles if a.feedback == -1)}")


news_tab, stats_tab = st.tabs(["📰 News", "📊 Stats"])


# ---------------------------------------------------------------------------
# 📰 News tab
# ---------------------------------------------------------------------------

with news_tab:
    if not shown:
        st.info("Nothing matches these filters. Try widening them in the sidebar.")

    # Show 30 at a time, with a "Show more" button, to keep the page fast.
    limit = st.session_state.get("limit", 30)

    for a in shown[:limit]:
        with st.container(border=True):
            text_col, vote_col = st.columns([12, 1])

            with text_col:
                score = f"**{a.relevance:.0f}/10**" if a.relevance is not None else "not scored yet"
                date = as_utc(a.published_at).strftime("%d %b %Y")
                emailed = " · ✉️ emailed" if a.emailed_at else ""
                st.caption(f"{label(a.source)} · {score} · {date}{emailed}")
                st.markdown(f"##### [{md_escape(a.title)}]({a.url})")
                if a.reason:
                    st.info(a.reason, icon="💡")
                if a.summary:
                    st.write(a.summary)

            with vote_col:
                # Clicking a highlighted (already chosen) button clears the vote.
                if st.button("👍", key=f"up-{a.id}", help="More like this",
                             type="primary" if a.feedback == 1 else "secondary"):
                    set_feedback(a.id, None if a.feedback == 1 else 1)
                    st.rerun()
                if st.button("👎", key=f"down-{a.id}", help="Less like this",
                             type="primary" if a.feedback == -1 else "secondary"):
                    set_feedback(a.id, None if a.feedback == -1 else -1)
                    st.rerun()

    if len(shown) > limit:
        if st.button(f"Show more ({len(shown) - limit} left)"):
            st.session_state.limit = limit + 30
            st.rerun()


# ---------------------------------------------------------------------------
# 📊 Stats tab
# ---------------------------------------------------------------------------

with stats_tab:
    df = pd.DataFrame(
        {
            "source": [label(a.source) for a in shown],
            "score": [a.relevance for a in shown],
            "day": [as_utc(a.published_at).date() for a in shown],
        }
    )
    if df.empty:
        st.info("No data for these filters.")
    else:
        left, right = st.columns(2)
        with left:
            st.subheader("Items per source")
            st.bar_chart(df["source"].value_counts())
        with right:
            st.subheader("Score distribution")
            scores = df["score"].dropna().round().astype(int)
            st.bar_chart(scores.value_counts().reindex(range(11), fill_value=0))

        st.subheader("Average score per source")
        st.caption("Low averages = a source that rarely matches your interests.")
        st.bar_chart(df.dropna(subset=["score"]).groupby("source")["score"].mean().round(1))

        st.subheader("Items per day")
        st.bar_chart(df["day"].value_counts().sort_index())
