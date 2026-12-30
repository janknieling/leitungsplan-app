FROM python:3.13-alpine

ARG BUILD_VERSION=dev
ARG BUILD_ARCH=aarch64
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"

# git nur für den Export, tzdata für die Uhrzeit. Sonst reine Standardbibliothek.
RUN apk add --no-cache git tzdata

WORKDIR /app
COPY server.py abgleich.py chat.py ./
COPY www ./www

CMD ["python", "-u", "server.py"]
