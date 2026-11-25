# A container image that runs the aggregator. Handy if you later want to run
# this on any server/cron host. GitHub Actions does NOT need this file — it
# installs Python directly — but it's here for portability.

FROM python:3.12-slim

# Don't buffer stdout/stderr, so logs appear immediately.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first (this layer is cached when code changes).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the project.
COPY . .

# Default command: run the daily job and send the email.
# Override with "--dry-run" when running the container if you just want a preview.
CMD ["python", "-m", "app.main"]
