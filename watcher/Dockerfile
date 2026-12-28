FROM python:3.12-slim
# tzdata : pour que TZ=Europe/Paris soit pris en compte (heures silencieuses, appels quotidiens)
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 HOME=/tmp
WORKDIR /app
# Aucune dépendance Python externe : uniquement la bibliothèque standard
COPY common.py watcher.py appeler.py news.py revue.py ./
CMD ["python", "watcher.py"]
