# Build only from the reviewed local runtime in an allowlisted context.
ARG T12_HOST_IMAGE=aqs-t12-host:execution-261225-0840
FROM ${T12_HOST_IMAGE}
COPY scripts/t12_enroll_agent.py scripts/t12_issuer.py /opt/aqs/scripts/
RUN --network=none python -E -s -B -c "from scripts import t12_issuer; from poc.dashboard.t12_observations import validate_observations; from poc.model_gateway.x02_protocol import VERIFICATION_TOKENS"
ENTRYPOINT ["python", "-E", "-s", "-B", "-m", "scripts.t12_issuer"]
CMD []
