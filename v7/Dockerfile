FROM python:3.11-slim
WORKDIR /app
COPY router/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt psycopg2-binary==2.9.10 psutil==6.1.1 aiohttp==3.11.18
COPY common.py .
COPY v7/*.py v7/*.html ./
