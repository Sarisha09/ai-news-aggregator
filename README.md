# 🤖 AI News Aggregator

Every morning this little Python app automatically:

1. **Scrapes** new AI news — YouTube videos (AI channels plus podcasts like Raj Shamani, Joe Rogan and Andrew Huberman), AI blogs (OpenAI, Google DeepMind, Google Developers, Hugging Face, LangChain, Latent Space, Simon Willison), top AI stories on Hacker News, and the Anthropic news page.
2. **Stores** them in PostgreSQL (skipping anything it's already seen).
3. **Uses AI** (Google Gemini, free tier) to score how relevant each item is to *you*, then summarises the ones worth reading. A normal day uses about 10 AI requests, under the free tier's 20-per-day limit.
4. **Emails** you a short, ranked digest of the top items (up to 8), each with a "why you'd care" note — **every day**. On a quiet day it sends the best 3 items anyway, and with no news at all a short "quiet day" note.

It runs for **free** using [Neon](https://neon.tech) (Postgres) + [GitHub Actions](https://docs.github.com/actions) (the daily timer).

Inspired by Dave Ebbelaar's *End-to-End GenAI Project*.

📄 **Full project report** (architecture, every module, deployment, problems solved, viva Q&A): [`docs/project_report.html`](docs/project_report.html)

---

## 📁 What's in here

```
app/
  config.py      # ALL your settings (channels, interests, counts)
  scrapers.py    # collect items from YouTube / blog RSS feeds / Anthropic
  database.py    # store articles in PostgreSQL (SQLAlchemy)
  agents.py      # 3 AI agents: batch relevance scores, summaries, email subject/intro
  emailer.py     # build + send the HTML email (or write a preview)
  main.py        # the conductor — runs the whole pipeline
dashboard.py     # the web app: browse, vote 👍/👎, stats
requirements.txt # Python libraries to install
.env.example     # template for your secrets (copy to .env)
docker-compose.yml  # a local Postgres database
Dockerfile          # optional: run the app in a container
.github/workflows/daily-digest.yml  # the free daily cron job
```

---

## 🧭 Part 1 — Run it on your own computer

### Step 1: Install Python things

Open a terminal in this folder and create a virtual environment (keeps libraries tidy):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> On Windows the activate command is `.venv\Scripts\activate` instead.

### Step 2: Start a local database

You need Docker Desktop installed. Then:

```bash
docker compose up -d
```

This starts PostgreSQL on `localhost:5432`. (To stop it later: `docker compose down`.)

### Step 3: Get your free keys

1. **Gemini API key** — go to <https://aistudio.google.com/apikey>, click *Create API key*, copy it.
2. **Gmail App Password** — turn on 2-Step Verification, then create an App Password at <https://myaccount.google.com/apppasswords>. It's a 16-character code; use it as `SMTP_PASSWORD` (not your normal Gmail password).

### Step 4: Add your secrets

```bash
cp .env.example .env
```

Open `.env` and fill in `LLM_API_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO`. Leave `DATABASE_URL` as-is for the local database.

### Step 5: Preview without sending an email

```bash
python -m app.main --dry-run
```

This scrapes, scores, summarises, and writes **`digest_preview.html`** — open it in your browser to see what your email would look like. Nothing is emailed. Great for testing!

### Step 6: Send the real email

```bash
python -m app.main
```

Check your inbox 🎉

---

## 🎨 Part 2 — Make it yours

Everything you'd want to change lives in **`app/config.py`**:

- **`YOUTUBE_CHANNELS`** — add the channel IDs you follow. (Find an ID by opening a channel and searching the page source for `channel_id`, or use a free "YouTube channel ID finder" site.)
- **`RSS_FEEDS`** — the blogs to read (OpenAI, DeepMind, Google Developers, Hugging Face, LangChain, Latent Space, Simon Willison, Hacker News). Add any blog with an RSS/Atom feed as one more `"name": "feed url"` line, and give it a label in `SOURCE_LABELS` in `emailer.py`.
- **`USER_PROFILE`** — describe your interests in plain English. The Curator agent reads this to score each item 0–10 and to write the 💡 "why you'd care" line on each card. Concrete examples work best.
- **`MIN_RELEVANCE`** — items scoring at least this much (default 5) count as worth reading and go in the normal digest.
- **`QUIET_DAY_ITEMS`** — on a quiet day (nothing scores `MIN_RELEVANCE`+), the email still comes with this many of the day's best items (default 3).
- **`TOP_N_ITEMS`** — the most items per email (default 8).
- **`LOOKBACK_HOURS`** — how far back to look (default 24).

---

## 🌐 Part 3 — The web dashboard

`dashboard.py` is a small web app (built with [Streamlit](https://streamlit.io), pure Python) for everything the pipeline collected — not just the 8 items in your email.

```bash
source .venv/bin/activate   # always activate the venv first!
streamlit run dashboard.py
```

> If you see `ModuleNotFoundError: No module named 'dotenv'`, the venv isn't active: your terminal is using your system Python instead. Run `source .venv/bin/activate` and try again. Your prompt shows `(.venv)` when it's active.

It opens at <http://localhost:8501>. You can:

- **📰 Browse and filter** every item by date, source, score, or your votes, and search titles.
- **👍 / 👎 vote** on items. Click a highlighted button again to undo. Your votes are saved in the database, and the next daily run shows them to the Curator agent as examples of your taste, so scoring improves over time.
- **📊 See stats**: items per source, score distribution, average score per source (a source that always scores low is one to drop), and items per day.

The dashboard reads the **same database** as the daily job, so locally it shows your local data. To use it online, host it (e.g. Streamlit Community Cloud) with the same `DATABASE_URL` as GitHub Actions, and **set `DASHBOARD_PASSWORD`**, or anyone with the link could see it and change your votes.

---

## ☁️ Part 4 — Run it free in the cloud (every morning)

### Step 1: Create a free Neon database

1. Sign up at <https://neon.tech> and create a project.
2. Copy its connection string. Make it SQLAlchemy-friendly by using the `postgresql+psycopg://` prefix, e.g.:
   ```
   postgresql+psycopg://user:pass@ep-xxx.aws.neon.tech/neondb?sslmode=require
   ```

### Step 2: Push this project to GitHub

```bash
git init
git add .
git commit -m "Initial commit: AI news aggregator"
# then create a repo on github.com and follow its "push an existing repo" steps
```

> `.env` is git-ignored, so your secrets stay private. ✅

### Step 3: Add your secrets to GitHub

In your repo: **Settings → Secrets and variables → Actions → New repository secret**. Add these five:

| Secret name     | Value                                   |
| --------------- | --------------------------------------- |
| `LLM_API_KEY`   | your Gemini key                         |
| `DATABASE_URL`  | your Neon connection string             |
| `SMTP_USER`     | your Gmail address                      |
| `SMTP_PASSWORD` | your Gmail App Password                 |
| `EMAIL_TO`      | where to send the digest                |

### Step 4: Turn it on

The workflow in `.github/workflows/daily-digest.yml` starts automatically at **02:15 UTC (7:45 AM IST)** every day, so the email arrives around **8:00 AM IST**. (A run takes about 10 minutes, and GitHub often starts scheduled jobs a few minutes late.)

To test it right away: go to the **Actions** tab → *Daily AI News Digest* → **Run workflow**. Watch the logs, then check your inbox.

---

## 🛟 Troubleshooting

- **No email / "Cannot start — please fix these settings"** → a required value in `.env` (or a GitHub Secret) is missing. The message lists exactly which one.
- **Gmail login error** → you must use a Gmail *App Password*, and 2-Step Verification must be on.
- **"429" / rate limit messages** → a per-minute limit is normal on the free tier; the app pauses and retries automatically.
- **"Gemini daily limit reached"** → the free tier allows ~20 requests per day (it resets after 24h). The run stops cleanly and the next run carries on where it left off. Testing many times in one day is the usual cause.
- **No transcript for a video** → not all videos have captions. The app falls back to the video title so it still works.
- **Email subject says "(quiet day)"** → nothing scored 5/10 or higher, so you got the best 3 items anyway. If it happens a lot, broaden `USER_PROFILE` or add sources.
- **Gemini 404 "model is no longer available"** → Google retired the model. The error message names the replacement; put it in `LLM_MODEL` in `config.py`.
- **Change the send time** → edit the `cron:` line in the workflow file. Cron is always UTC (IST = UTC + 5:30), written as `minute hour * * *`. Start it ~15 minutes before you want the email: e.g. for 9:00 AM IST use `15 3 * * *` (03:15 UTC = 8:45 AM IST).
- **Email arrives late** → GitHub can delay scheduled jobs, especially at busy times like the top of the hour. That's why the schedule uses :15, not :00.

---

## 🧠 How it fits together (the pipeline)

```
scrapers.py  ──►  database.py  ──►  agents.py  ──►  emailer.py
 (collect)        (store, dedupe)    (score, then     (send / preview)
                                      summarise
                                      the best)
                         ▲                                 │
                         └──────── main.py orchestrates ───┘
```

Enjoy your personal AI news feed! 📨
