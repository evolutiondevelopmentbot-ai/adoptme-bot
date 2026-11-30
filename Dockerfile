FROM python:3.12-slim
LABEL project=adoptme-bot
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot ./bot
COPY data/wishes.json ./data/wishes.json
# Без root: окремий користувач, пише лише в /app/data (змонтовано з сервера).
RUN useradd -r -u 10001 adoptme && mkdir -p /app/data && chown 10001 /app/data
USER 10001
EXPOSE 8080
CMD ["python", "-m", "bot.main"]
