FROM python:3.12-slim-bookworm
WORKDIR /app
COPY cloud_server.py ./
COPY automation/__init__.py automation/cloud_hub.py automation/cloud_protocol.py ./automation/
COPY web/ ./web/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080
CMD ["python", "-u", "cloud_server.py", "--host", "0.0.0.0", "--port", "8080", "--data-dir", "/data"]
