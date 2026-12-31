FROM python:3.13-alpine

ARG BUILD_VERSION=dev
ARG BUILD_ARCH=aarch64
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"

# tzdata für Tages- und Monatsgrenzen in Ortszeit. Sonst reine Standardbibliothek.
RUN apk add --no-cache tzdata

WORKDIR /app
COPY server.py influx.py rechnen.py wetter.py export.py zaehler.json ./
COPY www ./www

CMD ["python", "-u", "server.py"]
