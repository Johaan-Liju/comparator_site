# Pinned (with requirements.txt) to the versions the extraction was checked
# against: a new Debian or Tesseract can read scanned PDFs differently.
FROM python:3.12.16-slim-trixie

# Tesseract reads scanned (image-only) PDFs and photos of quotes.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as an unprivileged user.
RUN useradd --create-home appuser
USER appuser

# REQUIRE_AUTH=1 makes the app refuse to start unless APP_PASSWORD is set.
ENV REQUIRE_AUTH=1 \
    PYTHONUNBUFFERED=1

# Hosting platforms (Render, Railway, Cloud Run...) pass the port in $PORT.
# Workers are separate processes: the PDF library is not thread-safe.
# Timeout is generous because OCR on scanned PDFs can take a while.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --timeout 180 app:app"]
