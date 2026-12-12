# Imagen oficial de Playwright para Python (trae Chromium y sus dependencias).
# La versión de la imagen tiene que coincidir con la de requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.57.0-noble

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY vigia.py .

ENV PYTHONUNBUFFERED=1
CMD ["python", "vigia.py"]
