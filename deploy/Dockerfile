FROM python:3.11-slim-bookworm
WORKDIR /app
COPY requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY cloud_server.py mqtt_protocol.py ./
COPY automation/ ./automation/
COPY web/ ./web/
COPY config/default.json config/server.example.toml ./config/
COPY profiles/device_profiles.json ./profiles/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080
CMD ["python", "-u", "cloud_server.py", "--config", "/app/config/server.toml"]
