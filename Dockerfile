FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mqtt4mhi/ ./mqtt4mhi/
COPY app.py .

VOLUME ["/data"]
CMD ["python3", "app.py"]
