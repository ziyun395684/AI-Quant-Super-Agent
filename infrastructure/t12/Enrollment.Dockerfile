# Offline derivative of the reviewed local T12 image. Verify its exact ID and layers
# before and after build. This entrypoint never imports the dispatch CLI.
FROM aqs-t12-host:controlled-261224-2224
COPY poc/model_gateway/x02_custody.py poc/model_gateway/x02_enrollment.py /opt/aqs/poc/model_gateway/
COPY scripts/t12_enroll_agent.py /opt/aqs/scripts/
USER 10001:10001
RUN --network=none python -E -s -B -c "import scripts.t12_enroll_agent"
ENTRYPOINT ["python","-E","-s","-B","-m","scripts.t12_enroll_agent"]
CMD ["empty"]
