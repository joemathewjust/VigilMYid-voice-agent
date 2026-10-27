FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /data
ENV VOICE_DB=/data/voice_agent.db VOICE_OUTBOX=/data/outbox PORT=8080
# One worker keeps SQLite writes simple; threads handle concurrent calls.
CMD gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 60
