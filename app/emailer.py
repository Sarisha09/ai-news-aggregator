"""
emailer.py
==========
Builds a nice HTML email from the chosen items and either:
  - sends it via Gmail (smtplib + a Gmail App Password), or
  - writes it to a file (digest_preview.html) when running with --dry-run.
"""

import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.config import (
    DRY_RUN_OUTPUT_FILE,
    EMAIL_TO,
    SMTP_PASSWORD,
    SMTP_USER,
)

# A friendly label per source, used in the email.
SOURCE_LABELS = {
    "youtube": "📺 YouTube",
    "openai": "🟢 OpenAI",
    "anthropic": "🟣 Anthropic",
    "deepmind": "🔵 Google DeepMind",
    "huggingface": "🤗 Hugging Face",
    "simonwillison": "✍️ Simon Willison",
    "googledev": "🛠️ Google Developers",
    "langchain": "🦜 LangChain",
    "latentspace": "🎙️ Latent Space",
    "hackernews": "🟠 Hacker News",
}
# A source missing from this list still works: its card just shows its name.


def build_html(subject: str, intro: str, items: list[dict]) -> str:
    """Turn the subject/intro/items into a simple, email-safe HTML string."""
    # Inline styles are used on purpose: email clients ignore <style> blocks.
    cards = []
    for it in items:
        label = SOURCE_LABELS.get(it["source"], it["source"])
        score = it.get("relevance")
        score_badge = f"{score:.0f}/10" if score is not None else ""
        # The "why you'd care" line from the Curator agent (if we have one).
        reason = it.get("reason", "")
        reason_html = (
            f'<p style="font-size:13px;color:#1d4ed8;background:#eff6ff;'
            f'border-radius:6px;padding:8px 10px;margin:10px 0 0 0;">'
            f"💡 {reason}</p>"
            if reason
            else ""
        )
        cards.append(
            f"""
            <div style="margin:0 0 20px 0;padding:16px;border:1px solid #e5e7eb;
                        border-radius:10px;background:#ffffff;">
              <div style="font-size:12px;color:#6b7280;margin-bottom:6px;">
                {label} &nbsp;·&nbsp; <strong>{score_badge}</strong>
              </div>
              <a href="{it['url']}"
                 style="font-size:17px;font-weight:600;color:#111827;
                        text-decoration:none;">{it['title']}</a>
              <p style="font-size:14px;color:#374151;line-height:1.5;margin:8px 0 0 0;">
                {it.get('summary', '')}
              </p>
              {reason_html}
            </div>
            """
        )

    cards_html = "".join(cards)

    return f"""\
<!DOCTYPE html>
<html>
  <body style="margin:0;padding:0;background:#f3f4f6;
               font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">
    <div style="max-width:640px;margin:0 auto;padding:24px;">
      <h1 style="font-size:22px;color:#111827;margin:0 0 4px 0;">🤖 AI News Digest</h1>
      <p style="font-size:15px;color:#4b5563;line-height:1.6;margin:0 0 24px 0;">
        {intro}
      </p>
      {cards_html}
      <p style="font-size:12px;color:#9ca3af;text-align:center;margin-top:28px;">
        Sent by your personal AI News Aggregator.
      </p>
    </div>
  </body>
</html>
"""


def recipients() -> list[str]:
    """EMAIL_TO can hold several addresses separated by commas:
    EMAIL_TO=me@gmail.com,friend1@gmail.com,friend2@gmail.com
    """
    return [addr.strip() for addr in EMAIL_TO.split(",") if addr.strip()]


def send_email(subject: str, html_body: str) -> None:
    """Send the HTML email through Gmail's SMTP server over SSL.

    Each person gets their OWN copy (one email per address), so nobody
    can see the other recipients' email addresses.
    """
    to_list = recipients()

    # Gmail SSL endpoint is smtp.gmail.com on port 465.
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(SMTP_USER, SMTP_PASSWORD)
        for address in to_list:
            message = MIMEMultipart("alternative")
            message["Subject"] = subject
            message["From"] = SMTP_USER
            message["To"] = address
            # Attach the HTML part (clients that can't show HTML would ignore it).
            message.attach(MIMEText(html_body, "html"))
            server.sendmail(SMTP_USER, [address], message.as_string())

    # Print only a count, so the GitHub Actions log doesn't list addresses.
    print(f"  ✓ Email sent to {len(to_list)} recipient(s)")


def write_preview(subject: str, html_body: str) -> None:
    """Write the digest to a local HTML file instead of sending it."""
    with open(DRY_RUN_OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(f"<!-- SUBJECT: {subject} -->\n")
        f.write(html_body)
    print(f"  ✓ Dry run: wrote preview to {DRY_RUN_OUTPUT_FILE}")
