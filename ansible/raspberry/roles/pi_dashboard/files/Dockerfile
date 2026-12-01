FROM debian:trixie-slim
ARG PI5_HARDWARE=0
RUN apt-get update && apt-get install -y --no-install-recommends python3 tzdata ca-certificates \
    && if [ "$PI5_HARDWARE" = 1 ]; then apt-get install -y --no-install-recommends python3-libgpiod python3-spidev; fi \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pi5_dashboard.py dashboard_config.py service_checks.py pi5_dashboard_history.py dashboard.schema.json dashboard.example.json favicon-pi5-v2.png favicon-pi5-v3.ico favicon-pi4.png favicon-pi4.ico ./
COPY service-icons ./service-icons
COPY static ./static
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN install -d -o 1000 -g 1000 /app/state
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python3 -c "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8080/api/health',timeout=8))['ok']"
CMD ["python3", "/app/pi5_dashboard.py"]
