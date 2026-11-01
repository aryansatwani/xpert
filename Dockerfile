FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    DATA_DIR=/data \
    SECURE_COOKIES=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# accounts, per-user settings, secret key and the data cache live on a persistent volume
VOLUME ["/data"]
EXPOSE 8080
CMD ["python", "app.py"]
