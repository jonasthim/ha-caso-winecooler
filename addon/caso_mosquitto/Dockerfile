# The Supervisor passes BUILD_FROM; this add-on deliberately ignores it and
# builds on the upstream broker image, which is multi-arch.
FROM docker.io/eclipse-mosquitto:2.0

RUN apk add --no-cache jq openssl

COPY run.sh /run.sh
RUN chmod a+x /run.sh

ENTRYPOINT ["/run.sh"]
