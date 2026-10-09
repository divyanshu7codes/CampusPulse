FROM python:3.12-slim
# Local OCR engine for photo analysis (CPU only, English data). No network use at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Optional CLIP labels/embeddings. Off by default; enable with docker-compose.clip.yml.
# torch comes from the CPU-only index first, so the CUDA build is never installed.
ARG INSTALL_CLIP=false
COPY requirements-ai.txt .
RUN if [ "$INSTALL_CLIP" = "true" ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch>=2.5,<3" \
        && pip install --no-cache-dir -r requirements-ai.txt \
        && python -c "import torch, sys; sys.exit('CUDA build of torch installed' if torch.version.cuda else 0)"; \
    fi
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
RUN mkdir -p /app/uploads
EXPOSE 8000
# Apply migrations, then serve on the platform's PORT (Render sets it; 8000 otherwise). If a migration
# fails the API does not start. Compose overrides this command with the same steps on port 8000.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
