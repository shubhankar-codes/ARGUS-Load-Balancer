FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY scripts/benchmark_v5.py ./scripts/benchmark_v5.py
COPY experiments/v5-unseen-container.json ./experiments/v5-unseen-container.json
COPY experiments/v5-unseen-container.json ./evidence/test-plan-locked.json
COPY experiments/v5-policy-manifest.json ./evidence/training-final.json
ENTRYPOINT ["python", "scripts/benchmark_v5.py"]
