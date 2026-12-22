FROM python:3.11-slim
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /app
COPY gpu_agent/requirements.txt .
RUN pip3 install --no-cache-dir --timeout 120 --retries 10 -r requirements.txt
COPY gpu_agent/main.py common.py ./
COPY v7/argus-v6.pt /app/checkpoint.pt
CMD ["python3", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "9000"]
