FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY static ./static

RUN mkdir -p uploads

ENV APP_HOST=0.0.0.0 \
    APP_PORT=6000 \
    PYTHONUNBUFFERED=1

EXPOSE 6000

CMD ["python", "main.py"]
