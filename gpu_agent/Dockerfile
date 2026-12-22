FROM python:3.11-slim
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /app
COPY gpu_agent/requirements.txt .
RUN pip3 install --no-cache-dir --timeout 120 --retries 10 -r requirements.txt
COPY gpu_agent/main.py gpu_agent/train_offline.py gpu_agent/train_v5.py gpu_agent/simulator_v5.py common.py .
COPY gpu_agent/train_v6.py gpu_agent/compare_v6.py .
COPY gpu_agent/argus-v5.pt /app/model_weights/model-v5.pt
CMD ["python3", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "9000"]
