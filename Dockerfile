FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Utilisateur non-root par sécurité
RUN adduser -D -u 1000 botuser && mkdir -p /data && chown botuser:botuser /data

COPY bot.py /app/bot.py
COPY config.json /app/config.json

USER botuser

ENTRYPOINT ["python", "-u", "/app/bot.py"]
CMD ["--loop", "--config", "/app/config.json", "--state", "/data/state.json"]
