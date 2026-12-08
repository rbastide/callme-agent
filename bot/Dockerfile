FROM python:3.12-slim
# tzdata : pour que TZ=Europe/Paris soit pris en compte (l'agent dit bonjour ou bonsoir à la bonne heure)
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
# HOME=/tmp : le conteneur tourne avec ton UID (voir docker-compose.yml), sans compte dans l'image
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HOME=/tmp
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY bot.py .
CMD ["python", "bot.py"]
