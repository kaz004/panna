FROM python:3.13-slim

# Tesseract reads scanned pages, in Hindi and English.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-hin \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

ENV PANNA_MODELS=/srv/models PANNA_DATA=/data PANNA_HTTPS=1 PANNA_PROXY=1 PYTHONUNBUFFERED=1
COPY app app
# Save the search models inside the image, so a new server starts quickly and needs no download.
RUN python -c "from app import search; search.models()"
COPY static static

RUN useradd --system --no-create-home panna && mkdir -p /data && chown panna /data
USER panna

# Google Cloud Run gives the port in $PORT.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --log-level warning"]
