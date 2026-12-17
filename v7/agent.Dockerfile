FROM argus-load-balancer-gpu-agent:latest
COPY gpu_agent/main.py /app/main.py
COPY v7/checkpoint.pt /app/checkpoint.pt
