FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-libgpiod python3-spidev tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pi5_dashboard.py services.json bookmarks.json favicon-pi5-v2.png favicon-pi5-v3.ico favicon-pi4.png favicon-pi4.ico ./
COPY service-icons ./service-icons
COPY static ./static
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DASHBOARD_PORT=8080 \
    DASHBOARD_HOST_SOCKET=/run/pi5-dashboard-host/api.sock
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python3 -c "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8080/api/health',timeout=8))['ok']"
CMD ["python3", "/app/pi5_dashboard.py"]
