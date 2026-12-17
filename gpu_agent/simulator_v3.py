"""V3 domain-randomized training. No held-out HTTP test files are loaded here."""
import argparse
from collections import Counter
import heapq
import json
import math
import time

import numpy as np
import main
import common

class QueueEnvironment:
    def __init__(self,seed,length=500):
        self.rng=np.random.default_rng(seed);self.length=length;self.index=0
        self.capacities=self.rng.integers(1,5,size=5).tolist()
        self.base=self.rng.uniform(.7,1.5,size=5).tolist()
        self.arrivals=[];self.work=[];now=0.0
        for i in range(length):
            if i%60==0:
                rate=float(self.rng.choice([4,8,12,17,22]))
                nominal=float(self.rng.choice([90,180,350,520,750]))
            now+=float(self.rng.exponential(1/rate))
            self.arrivals.append(now)
            self.work.append(float(np.clip(self.rng.lognormal(np.log(nominal),.3),20,1400)))
        self.faults=[[] for _ in range(5)]
        if self.rng.random()<.85:
            for worker in self.rng.choice(5,size=int(self.rng.choice([1,1,2])),replace=False):
                start=float(self.rng.uniform(.15,.6)*now)
                duration=float(self.rng.uniform(3,min(12,max(3.01,now*.3))))
                self.faults[int(worker)].append((start,start+duration,float(self.rng.uniform(2,5))))
        self.slots=[[0.0]*capacity for capacity in self.capacities]
        self.jobs=[[] for _ in range(5)]
        self.events=[];self.event_id=0
        self.ratio=[1.0]*5;self.sample_at=[0.0]*5
        self.next_tick=0.0;self.snapshots=[{} for _ in range(5)]
        self.rewards=[];self.latencies=[];self.failures=0;self.actions=Counter()

    def process_events(self,until):
        while self.events and self.events[0][0]<=until:
            end,_,worker,ratio=heapq.heappop(self.events)
            self.ratio[worker]=.8*self.ratio[worker]+.2*ratio
            self.sample_at[worker]=end

    def snapshot(self,tick):
        for worker in range(5):
            self.jobs[worker]=[job for job in self.jobs[worker] if job['finish']>tick]
            jobs=[job for job in self.jobs[worker] if job['arrival']<=tick]
            active=[job for job in jobs if job['start']<=tick]
            queued=[job for job in jobs if job['start']>tick]
            overdue=max([1.0]+[(tick-job['start'])*1000/max(20,job['work_ms']) for job in active])
            self.snapshots[worker]={'capacity':self.capacities[worker],'pending':len(jobs),
                'nominal_work_ms':sum(job['work_ms'] for job in jobs),
                'oldest_wait_ms':max([0.0]+[(tick-job['arrival'])*1000 for job in queued]),
                'service_ratio':self.ratio[worker],'sample_age_s':max(0,tick-self.sample_at[worker]),
                'overdue_ratio':min(8,overdue),'timestamp':tick,'errors':0.0}

    def state(self):
        if self.index>=self.length:return [0.0]*40
        now=self.arrivals[self.index]
        while self.next_tick<=now:
            self.process_events(self.next_tick);self.snapshot(self.next_tick);self.next_tick+=.1
        self.process_events(now)
        state=[];self.estimates=[]
        for worker in range(5):
            # Router reservations expire on response/deadline, while remote queued work remains visible.
            local=[{'work_ms':job['work_ms'],'admitted_at':job['arrival']} for job in self.jobs[worker]
                   if job['arrival']<=now<min(job['finish'],job['arrival']+5)]
            features,estimate=common.encode_worker(self.snapshots[worker],local,self.work[self.index],now)
            state.extend(features);self.estimates.append(estimate)
        return state

    def step(self,action):
        now=self.arrivals[self.index];work=self.work[self.index]
        start=max(now,heapq.heappop(self.slots[action]))
        ratio=self.base[action]
        for low,high,multiplier in self.faults[action]:
            if low<=start<high:ratio*=multiplier
        ratio=min(8,ratio)
        finish=start+work*ratio/1000
        heapq.heappush(self.slots[action],finish)
        self.jobs[action].append({'arrival':now,'work_ms':work,'start':start,'finish':finish})
        self.event_id+=1;heapq.heappush(self.events,(finish,self.event_id,action,ratio))
        latency=(finish-now)*1000;success=latency<=5000
        observed=min(5000,latency);reward=common.reward(observed,success)
        self.actions[action]+=1;self.failures+=not success
        self.latencies.append(observed);self.rewards.append(reward);self.index+=1
        return self.state(),reward,self.index==self.length

def evaluate(agent,seeds=(200001,200002,200003,200004,200005,200006)):
    results={};rng=agent.rng.getstate()
    for policy in ['argus','round_robin','least_connections','telemetry_heuristic']:
        rewards=[];latencies=[];failures=0;actions=Counter()
        for seed in seeds:
            env=QueueEnvironment(seed,700);cursor=0
            while env.index<env.length:
                state=env.state()
                if policy=='argus':action=agent.select_action(state,explore=False)
                elif policy=='round_robin':action=env.index%5
                else:
                    now=env.arrivals[env.index]
                    if policy=='least_connections':
                        values=[sum(job['arrival']<=now<min(job['finish'],job['arrival']+5) for job in jobs) for jobs in env.jobs]
                    else:values=[item['heuristic_cost_ms'] for item in env.estimates]
                    minimum=min(values)
                    action=next((cursor+k)%5 for k in range(5) if values[(cursor+k)%5]<=minimum+1e-7)
                    cursor=(action+1)%5
                env.step(action)
            rewards.extend(env.rewards);latencies.extend(env.latencies);failures+=env.failures;actions.update(env.actions)
        results[policy]={'mean_reward':float(np.mean(rewards)),'mean_latency_ms':float(np.mean(latencies)),
                         'failure_percent':100*failures/len(rewards),'p95_ms':float(np.quantile(latencies,.95)),
                         'max_worker_share':max(actions.values())/len(rewards)}
    agent.rng.setstate(rng);return results

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transitions',type=int,default=100000)
    parser.add_argument('--seed',type=int,default=100001)
    parser.add_argument('--output',default='/app/model_weights/model-v3.pt')
    parser.add_argument('--report',default='/app/model_weights/offline-training-v3.json')
    args=parser.parse_args();agent=main.DQNAgent(seed=args.seed);started=time.monotonic();episode=0;candidates=[];best=-float('inf')
    while agent.observations<args.transitions:
        env=QueueEnvironment(args.seed+episode,500)
        while env.index<env.length and agent.observations<args.transitions:
            state=env.state();action=agent.select_action(state,explore=True)
            next_state,reward,done=env.step(action);agent.train(state,action,reward,next_state,done)
        episode+=1
        if agent.observations%5000==0:print('TRAIN_PROGRESS '+str(agent.observations),flush=True)
        if agent.observations%20000==0 or agent.observations==args.transitions:
            scores=evaluate(agent)
            item={'observations':agent.observations,'updates':agent.steps,'loss':agent.last_loss,'validation':scores}
            candidates.append(item);print('VALIDATION '+json.dumps(item),flush=True)
            if scores['argus']['mean_reward']>best:
                best=scores['argus']['mean_reward']
                agent.training_metadata={'stage':'v3_domain_randomized_simulation','training_seed_first':args.seed,
                    'training_seed_last':args.seed+episode-1,'selected_observations':agent.observations,
                    'validation_seeds':[200001,200002,200003,200004,200005,200006],
                    'selection_criterion':'highest independent simulation validation mean reward',
                    'validation':scores,'features':'capacity, observed normalized speed/overrun, true queued work and proxy reservations; no future faults',
                    'held_out_http_data_loaded':False}
                agent.save(args.output)
    report={'seed':args.seed,'training_seed_last':args.seed+episode-1,'transitions':agent.observations,'updates':agent.steps,
            'seconds':time.monotonic()-started,'candidates':candidates,'selected_validation_reward':best,'schema':main.SCHEMA}
    with open(args.report,'w') as file:json.dump(report,file,indent=2)
    print('OFFLINE_COMPLETE '+json.dumps(report),flush=True)
