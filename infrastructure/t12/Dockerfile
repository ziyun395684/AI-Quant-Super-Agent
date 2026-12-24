FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
WORKDIR /opt/aqs
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY infrastructure/t12/requirements.txt /opt/aqs/
# An operator must stage reviewed wheels locally. Never download at build time.
RUN --network=none --mount=type=bind,source=infrastructure/t12/wheels,target=/wheels,readonly \
    python -m pip install --no-index --no-cache-dir --only-binary=:all: --find-links=/wheels -r requirements.txt \
    && python -m pip check
COPY poc/ /opt/aqs/poc/
COPY scripts/t12_host.py /opt/aqs/scripts/t12_host.py
USER 10001:10001
RUN --network=none python -I -B scripts/t12_host.py --help
ENTRYPOINT ["python", "-I", "-B", "scripts/t12_host.py"]
CMD ["status"]
