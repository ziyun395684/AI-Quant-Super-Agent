# Build only from the reviewed local runtime in an allowlisted context.
FROM aqs-t12-host:execution-261225-0840
COPY scripts/t12_enroll_agent.py scripts/t12_issuer.py /opt/aqs/scripts/
RUN --network=none python -E -s -B -c "from scripts import t12_issuer; from poc.dashboard.t12_observations import validate_observations"
ENTRYPOINT ["python", "-E", "-s", "-B", "-m", "scripts.t12_issuer"]
CMD []
