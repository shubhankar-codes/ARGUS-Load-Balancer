"""V5 ensemble Double DQN with causal queue state and conservative policy improvement."""
from collections import deque
import hashlib
import math
import os
import random

import numpy as np
import torch
import torch.nn as nn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from prometheus_client import Counter, Gauge, CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

torch.set_num_threads(1)
torch.set_num_interop_threads(1)
SEED = int(os.getenv('DQN_SEED','42'))
torch.manual_seed(SEED)
device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
SCHEMA = 'argus-v5-risk-90'
MODEL_PATH = os.getenv('MODEL_PATH','model-v5.pt')
app = FastAPI()
epsilon_gauge = Gauge('dqn_epsilon','Training exploration probability')
updates_counter = Counter('dqn_updates_total','Minibatch optimizer updates')
reward_gauge = Gauge('dqn_avg_reward','Recent transition reward')
loss_gauge = Gauge('dqn_loss','Last minibatch Huber loss')
replay_gauge = Gauge('dqn_replay_size','Transitions available in replay')

class QNetwork(nn.Module):
    def __init__(self):
        super().__init__();self.local=nn.Sequential(nn.Linear(18,32),nn.SiLU(),nn.Linear(32,32),nn.SiLU())
        self.heads=nn.ModuleList([nn.Sequential(nn.Linear(114,32),nn.SiLU(),nn.Linear(32,1)) for _ in range(5)])
        self.values=nn.ModuleList([nn.Sequential(nn.Linear(64,32),nn.SiLU(),nn.Linear(32,1)) for _ in range(5)])
        for head in [*self.heads,*self.values]:nn.init.zeros_(head[-1].weight);nn.init.zeros_(head[-1].bias)
    def all_q(self,x):
        raw=x.reshape(-1,5,18);local=self.local(raw);context=torch.cat([local.mean(1),local.max(1).values],-1)
        joined=torch.cat([raw,local,context[:,None,:].expand(-1,5,-1)],-1)
        delay=(torch.expm1(raw[:,:,0])+torch.expm1(raw[:,:,3]))*.25
        t=delay.clamp(max=5);cost=t+.15*t.square()+5*(delay>5).float()+.01*(delay-5).clamp(min=0)
        result=[]
        for head,value in zip(self.heads,self.values):
            advantage=-cost+.15*(1+cost)*torch.tanh(head(joined).squeeze(-1))
            result.append(value(context)+advantage-advantage.mean(1,keepdim=True))
        return torch.stack(result,1)
    def forward(self,x):return self.all_q(x).mean(1)

class DQNAgent:
    def __init__(self,seed=SEED,batch_size=32,warmup=512,train_every=2):
        self.rng=random.Random(seed);torch.manual_seed(seed)
        self.q_net=QNetwork().to(device);self.target_net=QNetwork().to(device)
        self.target_net.load_state_dict(self.q_net.state_dict());self.target_net.eval()
        self.optimizer=torch.optim.AdamW(self.q_net.parameters(),lr=.0003,weight_decay=.00001)
        self.capacity=30000;self.replay=[];self.replay_cursor=0
        self.reward_history=deque(maxlen=500);self.batch_size=batch_size
        self.warmup=max(batch_size,warmup);self.train_every=train_every
        self.steps=0;self.observations=0;self.branch_samples=0;self.epsilon=.4;self.gamma=.95
        self.gate_std=1.5;self.gate_margin=.02;self.regret_fraction=.10;self.last_decision={}
        self.last_loss=None;self.training_metadata={}
    def decide(self,state,baseline_action=None):
        tensor=torch.as_tensor(state,dtype=torch.float32,device=device).reshape(1,90)
        raw=tensor.reshape(5,18)
        finishes=((raw[:,0].expm1()+raw[:,3].expm1())*250).detach().cpu().tolist()
        baseline=min(range(5),key=lambda i:finishes[i]) if baseline_action is None else baseline_action
        if finishes[baseline]>min(finishes)+.02:raise ValueError('Baseline is not a minimum predicted-finish worker')
        with torch.no_grad():q=self.q_net.all_q(tensor)[0]
        gains=q-q[:,baseline:baseline+1];mean=gains.mean(0);std=gains.std(0,unbiased=False)
        lcb=mean-self.gate_std*std
        allowed=torch.tensor([v<=finishes[baseline]*(1+self.regret_fraction)+25 for v in finishes],device=device)
        guard = self.training_metadata.get('burst_guard')
        if guard:
            # Feature 14 encodes arrivals per second over the preceding two seconds.
            burst = math.expm1(float(raw[baseline,14])) * 10 >= guard['min_rate']
            if not burst:
                allowed[:] = False
            else:
                allowed &= torch.tensor([v <= finishes[baseline] + guard['max_penalty_ms'] for v in finishes],device=device)
            allowed[baseline] = True
        safe=lcb.masked_fill(~allowed,-1e9);candidate=int(safe.argmax().item())
        accepted=candidate!=baseline and float(safe[candidate])>self.gate_margin
        action=candidate if accepted else baseline
        self.last_decision={'baseline_action':baseline,'candidate':candidate,'action':action,
          'reason':'learned' if accepted else 'heuristic_guard','gain_lcb':float(lcb[candidate]),
          'ensemble_std':float(std[candidate]),'baseline_finish_ms':finishes[baseline],'chosen_finish_ms':finishes[action]}
        return action
    def select_action(self,state,explore=True,baseline_action=None):
        if explore and self.rng.random()<self.epsilon:return self.rng.randrange(5)
        return self.decide(state,baseline_action)
    def train_all(self,state,rewards,next_states,done=False,mask=None,discount=None):
        s=np.asarray(state,dtype=np.float32);r=np.asarray(rewards,dtype=np.float32)
        s2=np.asarray(next_states,dtype=np.float32);valid=np.ones(5,dtype=np.float32) if mask is None else np.asarray(mask,dtype=np.float32)
        if not np.isfinite(s).all() or not np.isfinite(s2).all() or not np.isfinite(r).all():raise ValueError('Non-finite transition')
        item=(s,r,s2,float(0 if done else self.gamma) if discount is None else float(discount),valid)
        if len(self.replay)<self.capacity:self.replay.append(item)
        else:self.replay[self.replay_cursor]=item
        self.replay_cursor=(self.replay_cursor+1)%self.capacity
        self.observations+=1;self.branch_samples+=int(valid.sum());self.reward_history.append(float(r[valid>0].mean()))
        self.epsilon=max(.05,.4-.35*self.observations/40000)
        if len(self.replay)<self.warmup or self.observations%self.train_every:return None
        samples=self.rng.sample(self.replay,self.batch_size)
        states,rewards,following,discounts,masks=zip(*samples)
        a=torch.as_tensor(np.stack(states),device=device);r=torch.as_tensor(np.stack(rewards),device=device)
        b=torch.as_tensor(np.stack(following),device=device);m=torch.as_tensor(np.stack(masks),device=device)
        discount=torch.tensor(discounts,dtype=torch.float32,device=device)
        with torch.no_grad():
            flattened=b.reshape(-1,90);online=self.q_net(flattened)
            raw=flattened.reshape(-1,5,18);finish=(raw[:,:,0].expm1()+raw[:,:,3].expm1())*250
            allowed=finish<=finish.min(1,keepdim=True).values*(1+self.regret_fraction)+25
            best=online.masked_fill(~allowed,-1e9).argmax(1)
            target_all=self.target_net.all_q(flattened)
            future=target_all.gather(2,best[:,None,None].expand(-1,5,1)).squeeze(2).reshape(-1,5,5).transpose(1,2)
            target=r[:,None,:]+discount[:,None,None]*future
        current=self.q_net.all_q(a)
        bootstrap=torch.tensor([[self.rng.random()<.8 for _ in range(5)] for _ in samples],dtype=torch.float32,device=device)
        bootstrap[:,0]=1;weight=bootstrap[:,:,None]*m[:,None,:]
        td=(nn.functional.smooth_l1_loss(current,target,reduction='none')*weight).sum()/weight.sum()
        raw=a.reshape(-1,5,18);h=(raw[:,:,0].expm1()+raw[:,:,3].expm1()).argmin(1)
        hindex=h[:,None,None].expand(-1,5,1)
        contrast=nn.functional.smooth_l1_loss(current-current.gather(2,hindex),target-target.gather(2,hindex),reduction='none')
        anchor_valid=m.gather(1,h[:,None])[:,None,:]
        loss=td+.5*(contrast*weight*anchor_valid).sum()/weight.sum()
        self.optimizer.zero_grad();loss.backward();nn.utils.clip_grad_norm_(self.q_net.parameters(),5)
        self.optimizer.step();self.steps+=1
        if self.steps%250==0:self.target_net.load_state_dict(self.q_net.state_dict())
        self.last_loss=float(loss.item());return self.last_loss
    def train(self,state,action,reward,next_state,done=False):
        rewards=[0.0]*5;rewards[action]=reward;mask=[0.0]*5;mask[action]=1
        return self.train_all(state,rewards,[next_state]*5,done,mask)
    def save(self,path=None):
        path=path or MODEL_PATH;os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
        torch.save({'schema':SCHEMA,'q_net':self.q_net.state_dict(),'target_net':self.target_net.state_dict(),
                    'optimizer':self.optimizer.state_dict(),'epsilon':self.epsilon,'steps':self.steps,
                    'observations':self.observations,'branch_samples':self.branch_samples,'training_metadata':self.training_metadata,
                    'gate':{'std':self.gate_std,'margin':self.gate_margin,'regret_fraction':self.regret_fraction},'replay':self.replay,'replay_cursor':self.replay_cursor,'rng_state':self.rng.getstate()},path+'.tmp')
        os.replace(path+'.tmp',path)
    def load(self,path=None):
        path=path or MODEL_PATH
        if not os.path.exists(path):return
        checkpoint=torch.load(path,map_location=device)
        if checkpoint.get('schema')!=SCHEMA:raise ValueError('Checkpoint schema mismatch: v5 is separate from previous versions')
        self.q_net.load_state_dict(checkpoint['q_net']);self.target_net.load_state_dict(checkpoint['target_net'])
        self.optimizer.load_state_dict(checkpoint['optimizer']);self.epsilon=checkpoint['epsilon'];self.steps=checkpoint['steps']
        self.observations=checkpoint['observations'];self.branch_samples=checkpoint['branch_samples']
        self.training_metadata=checkpoint.get('training_metadata',{});self.replay=checkpoint.get('replay',[])
        gate=checkpoint.get('gate',{});self.gate_std=gate.get('std',1.5);self.gate_margin=gate.get('margin',.02);self.regret_fraction=gate.get('regret_fraction',.1)
        if self.regret_fraction!=.1:raise ValueError('V5 runtime requires the fixed 10% regret envelope')
        self.replay_cursor=checkpoint.get('replay_cursor',0)
        if 'rng_state' in checkpoint:self.rng.setstate(checkpoint['rng_state'])

agent=DQNAgent()
agent.load()
evaluation_mode=os.getenv('DQN_EVALUATION_MODE','false').lower()=='true'

def model_fingerprint():
    digest=hashlib.sha256()
    for name,value in sorted(agent.q_net.state_dict().items()):
        digest.update(name.encode())
        digest.update(value.detach().cpu().numpy().tobytes())
    import json
    digest.update(json.dumps({"std":agent.gate_std,"margin":agent.gate_margin,"regret":agent.regret_fraction},sort_keys=True).encode())
    if 'burst_guard' in agent.training_metadata:
        digest.update(json.dumps(agent.training_metadata['burst_guard'],sort_keys=True).encode())
    return digest.hexdigest()

def update_metrics(loss=None):
    epsilon_gauge.set(agent.epsilon)
    replay_gauge.set(len(agent.replay))
    reward_gauge.set(sum(agent.reward_history)/max(1,len(agent.reward_history)))
    if loss is not None:
        updates_counter.inc()
        loss_gauge.set(loss)
update_metrics()

class PredictRequest(BaseModel):
    baseline_action: int | None=Field(default=None,ge=0,le=4)
    explore: bool=True
    state: list[float]=Field(min_length=90,max_length=90)

class TrainRequest(BaseModel):
    state: list[float]=Field(min_length=90,max_length=90)
    action: int=Field(ge=0,le=4)
    reward: float=Field(allow_inf_nan=False)
    next_state: list[float]=Field(min_length=90,max_length=90)
    done: bool=False

@app.post('/predict')
async def predict(req:PredictRequest):
    state=req.state
    if not all(math.isfinite(v) and v>=0 for v in state):raise HTTPException(422,'Non-finite state')
    kwargs={} if req.baseline_action is None else {'baseline_action':req.baseline_action}
    try:action=agent.select_action(state,**kwargs) if req.explore and not evaluation_mode else agent.select_action(state,explore=False,**kwargs)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return {'action':action,'epsilon':agent.epsilon,'steps':agent.steps,'schema':SCHEMA,'evaluation_mode':evaluation_mode,'decision':agent.last_decision}

@app.post('/train')
async def train(req:TrainRequest):
    if evaluation_mode:raise HTTPException(409,'Model frozen for benchmark evaluation')
    try:loss=agent.train(req.state,req.action,req.reward,req.next_state,req.done)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    update_metrics(loss)
    if agent.observations%1000==0:agent.save()
    return {'loss':loss,'epsilon':agent.epsilon,'observations':agent.observations,'updates':agent.steps}

@app.get('/stats')
async def stats():
    return {'epsilon':agent.epsilon,'total_updates':agent.steps,'observations':agent.observations,
            'branch_samples':agent.branch_samples,'replay_size':len(agent.replay),'avg_reward':sum(agent.reward_history)/max(1,len(agent.reward_history)),
            'loss':agent.last_loss,'device':str(device),'schema':SCHEMA,'evaluation_mode':evaluation_mode,
            'model_sha256':model_fingerprint(),'training_metadata':agent.training_metadata,'gate':{'std':agent.gate_std,'margin':agent.gate_margin,'regret_fraction':agent.regret_fraction}}

@app.get('/metrics')
async def metrics():
    return Response(generate_latest(),headers={'Content-Type':CONTENT_TYPE_LATEST})

class EvaluationRequest(BaseModel):
    enabled: bool

@app.post('/evaluation')
async def evaluation(req:EvaluationRequest):
    global evaluation_mode
    evaluation_mode=req.enabled
    if evaluation_mode:agent.save()
    return {'evaluation_mode':evaluation_mode,'model_sha256':model_fingerprint(),
            'total_updates':agent.steps,'observations':agent.observations,'schema':SCHEMA}
