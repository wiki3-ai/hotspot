FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
 && apt-get install -y --no-install-recommends squid-openssl ca-certificates openssl python3 \
 && rm -rf /var/lib/apt/lists/*

EXPOSE 3128

CMD ["/usr/sbin/squid", "-N", "-f", "/etc/squid/squid.conf"]
