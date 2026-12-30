FROM debian:trixie-slim
COPY install-deps.sh /tmp/
RUN /tmp/install-deps.sh && rm -rf /var/lib/apt/lists/*
WORKDIR /repo
