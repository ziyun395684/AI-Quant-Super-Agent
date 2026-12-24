FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
WORKDIR /opt/aqs
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY infrastructure/t12/requirements.txt /opt/aqs/
COPY poc/model_gateway/x02_build_gate.py /opt/aqs/x02_build_gate.py
ARG T12_LOCK_SHA256
# An operator must stage reviewed wheels locally. Never download at build time.
RUN --network=none --mount=type=bind,source=infrastructure/t12/wheels,target=/opt/aqs/wheels,readonly \
    --mount=type=secret,id=t12_lock,required=true,target=/tmp/t12-lock.json \
    python -I -B x02_build_gate.py > /tmp/t12-reviewed.txt \
    && python -m pip install --require-hashes --no-index --no-cache-dir --only-binary=:all: --find-links=/opt/aqs/wheels -r /tmp/t12-reviewed.txt \
    && python -m pip check
COPY poc/ /opt/aqs/poc/
COPY scripts/t12_host.py /opt/aqs/scripts/t12_host.py
USER 10001:10001
RUN --network=none python -I -B scripts/t12_host.py --help
RUN --network=none python -E -s -B -c "import poc.model_gateway.x02_custody"
ENTRYPOINT ["python", "-I", "-B", "scripts/t12_host.py"]
CMD ["status"]
