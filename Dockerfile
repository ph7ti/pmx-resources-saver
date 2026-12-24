FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System dependencies for WeasyPrint PDF rendering and TLS generation
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    libpango-1.0-0 \
    libharfbuzz0b \
    libpangoft2-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    shared-mime-info \
    openssl \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip -q && pip install -r requirements.txt -q "weasyprint>=60.0"

COPY . .

RUN mkdir -p /app/data /app/certs && python manage.py collectstatic --noinput

EXPOSE 8443

CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py init_app && exec gunicorn config.wsgi:application --bind 0.0.0.0:8443 --workers 2 --threads 2 --timeout 60"]
