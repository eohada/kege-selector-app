ARG BASE_IMAGE=boostudy-web_green:latest
FROM ${BASE_IMAGE}

ARG BASE_IMAGE
ARG SOURCE_REVISION
ARG BASE_IMAGE_ID
ARG BASE_REVISION

COPY --chown=0:0 app/telegram/polling.py /app/app/telegram/polling.py

LABEL org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.base.name="${BASE_IMAGE}" \
      org.opencontainers.image.base.id="${BASE_IMAGE_ID}" \
      org.opencontainers.image.base.revision="${BASE_REVISION}" \
      org.oristera.runtime.component="telegram-poller"

CMD ["python3"]
