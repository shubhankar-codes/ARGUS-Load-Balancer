import torch
import torch.nn as nn
import numpy as np
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from prometheus_client import Gauge, Counter, generate_latest
from starlette.responses import PlainTextResponse
import os

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
if device.type == "cpu":
    print("⚠️  Running on CPU — training will be slower but works fine for testing")
else:
    print("✅ Running on CUDA GPU — fast training")
print(f"🚀 GPU Agent running on: {device}")

# Prometheus metrics
epsilon_gauge = Gauge("dqn_epsilon", "Current epsilon")
updates_counter = Counter("dqn_updates_total", "Total updates")
reward_gauge = Gauge("dqn_avg_reward", "Average reward")

# Neural Network
class QNetwork(nn.Module):
    def __init__(self, state_dim=20, action_dim=5):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(state_dim, 256),
            nn.ReLU(),
            nn.Linear(256, 128),
            nn.ReLU(),
            nn.Linear(128, 64),
            nn.ReLU(),
            nn.Linear(64, action_dim)
        )

    def forward(self, x):
        return self.net(x)

# DQN Agent
class DQNAgent:
    def __init__(self):
        self.q_net = QNetwork().to(device)
        self.target_net = QNetwork().to(device)
        self.target_net.load_state_dict(self.q_net.state_dict())
        self.optimizer = torch.optim.Adam(self.q_net.parameters(), lr=0.001)
        self.epsilon = 1.0
        self.steps = 0
        self.reward_history = []

    def select_action(self, state: list) -> int:
        if np.random.random() < self.epsilon:
            return np.random.randint(5)
        with torch.no_grad():
            s = torch.FloatTensor(state).unsqueeze(0).to(device)
            q_values = self.q_net(s)
            return q_values.argmax().item()

    def train(self, state, action, reward, next_state):
        s = torch.FloatTensor(state).unsqueeze(0).to(device)
        s2 = torch.FloatTensor(next_state).unsqueeze(0).to(device)

        with torch.no_grad():
            max_next_q = self.target_net(s2).max().item()

        target = reward + 0.99 * max_next_q
        current_q = self.q_net(s)[0][action]
        loss = nn.functional.mse_loss(
            current_q,
            torch.tensor(target, dtype=torch.float32).to(device)
        )

        self.optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.q_net.parameters(), 1.0)
        self.optimizer.step()

        self.epsilon = max(0.05, self.epsilon * 0.995)
        self.steps += 1

        if self.steps % 100 == 0:
            self.target_net.load_state_dict(self.q_net.state_dict())

        self.reward_history.append(reward)
        if len(self.reward_history) > 100:
            self.reward_history.pop(0)

        epsilon_gauge.set(self.epsilon)
        updates_counter.inc()
        if self.reward_history:
            reward_gauge.set(sum(self.reward_history) / len(self.reward_history))

        return loss.item()

    def save(self, path="model.pt"):
        torch.save({
            "q_net": self.q_net.state_dict(),
            "epsilon": self.epsilon,
            "steps": self.steps,
        }, path)

    def load(self, path="model.pt"):
        if os.path.exists(path):
            ckpt = torch.load(path, map_location=device)
            self.q_net.load_state_dict(ckpt["q_net"])
            self.target_net.load_state_dict(ckpt["q_net"])
            self.epsilon = ckpt["epsilon"]
            self.steps = ckpt["steps"]
            print(f"✅ Model loaded — epsilon={self.epsilon:.3f} steps={self.steps}")

agent = DQNAgent()
agent.load()

# API
class PredictRequest(BaseModel):
    cpus: list[float]
    queues: list[float]
    latencies: list[float]
    errors: list[float]

class TrainRequest(BaseModel):
    state: list[float]
    action: int
    reward: float
    next_state: list[float]

@app.post("/predict")
async def predict(req: PredictRequest):
    state = req.cpus + req.queues + req.latencies + req.errors
    action = agent.select_action(state)
    return {
        "action": action,
        "epsilon": agent.epsilon,
        "steps": agent.steps
    }

@app.post("/train")
async def train(req: TrainRequest):
    loss = agent.train(req.state, req.action, req.reward, req.next_state)
    if agent.steps % 500 == 0:
        agent.save()
    return {"loss": loss, "epsilon": agent.epsilon}

@app.get("/stats")
async def stats():
    avg_reward = sum(agent.reward_history) / max(1, len(agent.reward_history))
    return {
        "epsilon": agent.epsilon,
        "total_updates": agent.steps,
        "avg_reward": avg_reward,
        "device": str(device)
    }

@app.get("/metrics")
async def metrics():
    return PlainTextResponse(generate_latest())