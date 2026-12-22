FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -g 10001 sandboxuser \
    && useradd -u 10001 -g sandboxuser --no-create-home --shell /usr/sbin/nologin sandboxuser

WORKDIR /app

COPY worker.py /app/worker.py

RUN chmod 444 /app/worker.py

USER 10001:10001

ENTRYPOINT ["python", "-I", "/app/worker.py"]
