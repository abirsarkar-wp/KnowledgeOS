FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements-rerank.txt ./
ARG WITH_RERANK=0
RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$WITH_RERANK" = "1" ]; then pip install --no-cache-dir -r requirements-rerank.txt; fi
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
# create mount points owned by kos so Docker initialises the named volumes with that owner
RUN useradd -m kos && mkdir -p /data/uploads /home/kos/.cache && chown kos /data/uploads /home/kos/.cache
USER kos
HEALTHCHECK --interval=10s --retries=12 CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
