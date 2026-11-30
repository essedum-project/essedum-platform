FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY executor/ executor/

RUN useradd --uid 1000 --create-home executor
USER 1000

EXPOSE 5010
CMD ["gunicorn", "--bind", "0.0.0.0:5010", "--workers", "1", "--threads", "8", \
     "--access-logfile", "-", "executor.app:create_app()"]
