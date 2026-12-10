FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mqtt4mhi/ ./mqtt4mhi/
COPY app.py .
COPY LICENSE THIRD-PARTY-NOTICES.md ./

VOLUME ["/data"]
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 \
  CMD ["python3", "app.py", "--healthcheck"]
CMD ["python3", "app.py"]
