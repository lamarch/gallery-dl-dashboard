# gallery-dl at an exact release from PyPI (the official images only publish
# "latest", which can lag behind, and daily "dev" builds).
# Upgrade: change GALLERY_DL_VERSION (here or in compose.yml), then
#   docker compose build fb-dl && docker compose up -d fb-dl
FROM python:3.14-alpine
ARG GALLERY_DL_VERSION=1.32.22
ENV LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1
# ffmpeg: only for videos with separate audio
RUN apk add --no-cache ffmpeg \
 && pip install --no-cache-dir --disable-pip-version-check --root-user-action ignore \
      "gallery-dl==${GALLERY_DL_VERSION}" \
 && gallery-dl --version
ENTRYPOINT ["gallery-dl"]
