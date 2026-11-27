"""
database.py
===========
Stores articles in PostgreSQL using SQLAlchemy (an ORM — it lets us work
with Python objects instead of writing raw SQL).

One table: "articles". We use the article URL as a unique key, so we never
store the same item twice (great for a daily job that re-reads the same feeds).
"""

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, defer, mapped_column

from app.config import DATABASE_URL


# A "Base" class that all our table classes inherit from.
class Base(DeclarativeBase):
    pass


class Article(Base):
    """One row = one news item (a video, blog post, etc.)."""

    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # The link to the item. Marked unique so duplicates are rejected.
    url: Mapped[str] = mapped_column(String(1000), nullable=False)

    source: Mapped[str] = mapped_column(String(50))        # "youtube" / "openai" / "anthropic"
    title: Mapped[str] = mapped_column(String(500))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # The cleaned article/transcript text, in markdown.
    content_md: Mapped[str] = mapped_column(Text, default="")

    # Filled in later by the AI agents:
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance: Mapped[float | None] = mapped_column(Float, nullable=True)
    # One sentence from the Curator agent: why this item matters to you.
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Your vote from the web dashboard: 1 = 👍, -1 = 👎, NULL = not rated.
    # The Curator agent uses these to learn your taste.
    feedback: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # When (if ever) this item was included in a sent email.
    emailed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # Belt-and-braces: tell the database the url column must be unique.
    __table_args__ = (UniqueConstraint("url", name="uq_articles_url"),)


class DigestLog(Base):
    """One row per day a digest email was sent.

    The daily job can be started by more than one timer (GitHub's own
    schedule is sometimes hours late, so an outside timer starts it too).
    Before sending, main.py checks this table so nobody ever gets two
    emails on the same day.
    """

    __tablename__ = "digest_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The day in India time, like "2026-11-27". Unique: one email per day.
    sent_on: Mapped[str] = mapped_column(String(10), unique=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


# The "engine" is our connection to the database.
# pool_pre_ping=True quietly reconnects if a cloud DB dropped an idle connection.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)


def init_db() -> None:
    """Create the articles table if needed, and add any new columns.

    Safe to call every run.
    """
    Base.metadata.create_all(engine)
    _add_missing_columns()


def _add_missing_columns() -> None:
    """A tiny "migration" helper.

    create_all() only creates tables that don't exist; it never changes an
    existing table. So when we add a new column to the Article class (like
    'reason' or 'feedback'), an existing database (e.g. on Neon) wouldn't
    have it, and every query would crash. This adds any missing columns.
    """
    existing = {col["name"] for col in inspect(engine).get_columns("articles")}
    table = Base.metadata.tables["articles"]
    with engine.begin() as conn:
        for column in table.columns:
            if column.name not in existing:
                col_type = column.type.compile(dialect=engine.dialect)
                print(f"  (database) adding new column: {column.name}")
                conn.execute(
                    text(f"ALTER TABLE articles ADD COLUMN {column.name} {col_type}")
                )


def save_article(item: dict) -> Article | None:
    """
    Insert one scraped item (a plain dict from scrapers.py).

    Returns the new Article if it was inserted, or None if we already had
    that URL (duplicate — skipped).
    """
    with Session(engine) as session:
        # Already stored? Then skip it.
        existing = session.scalar(select(Article).where(Article.url == item["url"]))
        if existing is not None:
            return None

        article = Article(
            url=item["url"],
            source=item["source"],
            title=item["title"],
            published_at=item["published_at"],
            content_md=item.get("content_md", ""),
        )
        session.add(article)
        session.commit()
        session.refresh(article)  # reload so article.id is populated
        return article


# Each article goes through two AI steps:
#   1. SCORE it (Curator agent)    -> fills relevance + reason
#   2. SUMMARISE it (Digest agent) -> fills summary, but ONLY if it scored
#      high enough to be emailed. Low scorers never use up a summary call.
# "Not done yet" is stored as NULL, so if a step fails or we run out of
# daily AI quota, the next run simply picks up where this one stopped.


def get_articles_needing_score() -> list[Article]:
    """Articles that have been scraped but not yet scored."""
    with Session(engine) as session:
        rows = session.scalars(
            select(Article).where(Article.relevance.is_(None))
        ).all()
        # Detach from the session so we can use them after it closes.
        session.expunge_all()
        return list(rows)


def save_score(article_id: int, relevance: float, reason: str) -> None:
    """Save the Curator agent's 0-10 score and 'why you'd care' reason."""
    with Session(engine) as session:
        article = session.get(Article, article_id)
        if article is not None:
            article.relevance = relevance
            article.reason = reason
            session.commit()


def get_articles_needing_summary(
    min_relevance: float, limit: int, since: datetime | None = None
) -> list[Article]:
    """
    High scorers that still need a summary: scored at least min_relevance,
    not summarised, not emailed yet. Best first, at most 'limit' of them
    (no point summarising more than fit in one email).
    If 'since' is given, only items stored after that time count.
    """
    with Session(engine) as session:
        query = (
            select(Article)
            .where(Article.relevance >= min_relevance)
            .where(Article.summary.is_(None))
            .where(Article.emailed_at.is_(None))
        )
        if since is not None:
            query = query.where(Article.created_at >= since)
        rows = session.scalars(
            query.order_by(Article.relevance.desc()).limit(limit)
        ).all()
        session.expunge_all()
        return list(rows)


def save_summary(article_id: int, summary: str) -> None:
    """Save the Digest agent's 2-3 sentence summary."""
    with Session(engine) as session:
        article = session.get(Article, article_id)
        if article is not None:
            article.summary = summary
            session.commit()


def get_top_unsent(
    limit: int, min_relevance: float = 0, since: datetime | None = None
) -> list[Article]:
    """
    The best items to email: scored, not yet emailed, scoring at least
    min_relevance, sorted by relevance (highest first).
    Items whose AI summary failed are included too (main.py shows a short
    excerpt instead), so a Gemini outage never empties your email.
    If 'since' is given, only items stored after that time count.
    """
    with Session(engine) as session:
        query = (
            select(Article)
            .where(Article.relevance.is_not(None))
            .where(Article.emailed_at.is_(None))
            .where(Article.relevance >= min_relevance)
        )
        if since is not None:
            query = query.where(Article.created_at >= since)
        rows = session.scalars(
            query.order_by(Article.relevance.desc()).limit(limit)
        ).all()
        session.expunge_all()
        return list(rows)


def mark_emailed(article_ids: list[int]) -> None:
    """Stamp items as sent so they never appear in a future digest."""
    if not article_ids:
        return
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        for article_id in article_ids:
            article = session.get(Article, article_id)
            if article is not None:
                article.emailed_at = now
        session.commit()


# ---------------------------------------------------------------------------
# Feedback (👍 / 👎 from the web dashboard)
# ---------------------------------------------------------------------------

def set_feedback(article_id: int, value: int | None) -> None:
    """Save your vote: 1 = 👍, -1 = 👎, None = clear the vote."""
    with Session(engine) as session:
        article = session.get(Article, article_id)
        if article is not None:
            article.feedback = value
            session.commit()


def get_feedback_examples(limit: int = 10) -> tuple[list[str], list[str]]:
    """Titles of items you liked and disliked (newest first).

    The Curator agent reads these as examples of your taste.
    Returns (liked_titles, disliked_titles).
    """
    with Session(engine) as session:
        liked = session.scalars(
            select(Article.title)
            .where(Article.feedback == 1)
            .order_by(Article.id.desc())
            .limit(limit)
        ).all()
        disliked = session.scalars(
            select(Article.title)
            .where(Article.feedback == -1)
            .order_by(Article.id.desc())
            .limit(limit)
        ).all()
        return list(liked), list(disliked)


# ---------------------------------------------------------------------------
# Reading for the web dashboard
# ---------------------------------------------------------------------------

def get_all_articles() -> list[Article]:
    """Every article, newest first. The dashboard filters these itself.

    (Fine for a personal app: even a year of news is only a few thousand rows.
    We skip the big content_md column to keep it fast.)
    """
    with Session(engine) as session:
        rows = session.scalars(
            select(Article)
            .options(defer(Article.content_md))  # don't load the full text
            .order_by(Article.published_at.desc())
        ).all()
        session.expunge_all()
        return list(rows)


def digest_sent_on(day: str) -> bool:
    """True if a digest was already emailed on this day ("YYYY-MM-DD")."""
    with Session(engine) as session:
        found = session.scalar(select(DigestLog).where(DigestLog.sent_on == day))
        return found is not None


def record_digest_sent(day: str) -> None:
    """Remember that today's digest went out (ignored if already recorded)."""
    if digest_sent_on(day):
        return
    with Session(engine) as session:
        session.add(DigestLog(sent_on=day))
        session.commit()
