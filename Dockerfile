FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Seul cron est nécessaire (planification des notifications). L'export PDF
# utilise ReportLab, en Python pur : aucune bibliothèque système à installer,
# et un comportement identique sous Windows et sous Linux — ce qui permet de
# tester les exports en développement. Voir DECISIONS.md.
RUN apt-get update && apt-get install -y --no-install-recommends \
    cron \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN chmod +x /app/docker/entrypoint.sh /app/docker/cron/entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
