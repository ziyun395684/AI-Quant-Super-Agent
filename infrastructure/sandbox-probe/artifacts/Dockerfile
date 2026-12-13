# Fixed synthetic case only; no injected commands, paths, workers or user code.
FROM docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe AS probe-tools
FROM scratch
COPY --from=probe-tools / /
COPY --chmod=0555 fixture.sh /aqs-fixture
USER 10001:10001
ENTRYPOINT ["/bin/sh", "/aqs-fixture"]
