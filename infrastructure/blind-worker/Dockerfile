# Fixed synthetic blind worker only; no injected commands, paths, workers, or user code.
FROM docker.io/library/python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY poc /app/poc
COPY config /app/config

USER 10001:10001
ENTRYPOINT ["python3", "-B", "-s", "-m", "poc.security.blind_worker"]
CMD ["worker"]
