# ── Stage 1: Builder ──────────────────────────────────────────
# Compile/install wheels into a clean prefix, then strip bloat
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Install dependencies into /install and strip test suites, pycache & unneeded files
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt \
    && find /install -type d -name "tests" -prune -exec rm -rf {} + \
    && find /install -type d -name "test" -prune -exec rm -rf {} + \
    && find /install -type d -name "__pycache__" -prune -exec rm -rf {} + \
    && find /install -name "*.pyc" -delete \
    && find /install -name "*.pyo" -delete


# ── Stage 2: Runtime (lean) ───────────────────────────────────
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata/ \
    PYTHONPATH=/app

WORKDIR /app

# Only runtime libraries — no build tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    tesseract-ocr \
    poppler-utils \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

# Copy pre-built, stripped Python packages from builder
COPY --from=builder /install /usr/local

# Copy application code into /app/backend namespace
COPY . ./backend

# Purge any stray __pycache__ or temporary files from code copy
RUN find /app -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true

EXPOSE 8000

# Start FastAPI server
CMD ["uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
