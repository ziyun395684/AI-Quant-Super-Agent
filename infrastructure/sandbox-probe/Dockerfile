# Synthetic POC-22 enforcement probe, not an Agent runtime image.
# Reuse the verified/pinned project PoC base already present on the daemon.
FROM docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe AS probe-tools

# Start without the Redis image configuration (in particular, no /data VOLUME).
FROM scratch
COPY --from=probe-tools / /
COPY --chmod=0555 probe.sh /aqs-probe
USER 10001:10001
WORKDIR /
ENTRYPOINT ["/bin/sh", "/aqs-probe"]
CMD []
