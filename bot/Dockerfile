FROM python:3.12-slim
# HOME=/tmp : le conteneur tourne avec ton UID (voir docker-compose.yml), sans compte dans l'image
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HOME=/tmp
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY bot.py .
CMD ["python", "bot.py"]
