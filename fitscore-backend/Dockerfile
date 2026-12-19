FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_HEADLESS=0

COPY requirements.txt .

# xvfb gives headed Chrome a display inside the container. Foundit blocks
# headless browsers, so the browser check needs a real window.
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && pip install -r requirements.txt \
    && python -m playwright install --with-deps chromium

COPY . .

EXPOSE 8000

# dev_server.py sets the event loop that works on both Windows and Linux.
CMD ["xvfb-run", "-a", "python", "dev_server.py"]
