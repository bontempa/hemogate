# Context generated from a trusted local build by image.sh, never the source tree.
FROM scratch
ARG VERSION=dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="hemogate" \
      org.opencontainers.image.description="Hemo suite HTTPS reverse proxy" \
      org.opencontainers.image.source="https://github.com/bontempa/hemogate" \
      org.opencontainers.image.version="$VERSION" \
      org.opencontainers.image.revision="$REVISION"
COPY root/ /
USER 65532:65532
ENTRYPOINT ["/hemogate"]
