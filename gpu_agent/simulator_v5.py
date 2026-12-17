"""Causal queue simulator with independent telemetry clocks and RPC/service jitter."""
import copy,heapq,math,statistics
from collections import Counter
import numpy as np
import common

class QueueEnvironment:
    def __init__(self,seed,length=500,category=None):
        rng=np.random.default_rng(seed);self.length=length;self.index=0
        self.capacities=[1,1,2,3,3];rng.shuffle(self.capacities)
        self.base=rng.uniform(.75,1.3,5).tolist()
        if category=='temporary_slowdown' or (category is None and rng.random()<.3):self.capacities=[2]*5;self.base=[1.0]*5
        if category is None and rng.random()<.2:self.capacities=rng.integers(1,5,5).tolist()
        self.arrivals=[];self.work=[];now=0
        rate_low=float(rng.uniform(4,6));rate_high=float(rng.uniform(16,21))
        for _ in range(length):
            phase=now%24;rate=rate_high if 5<=phase<19 else rate_low
            now+=float(rng.exponential(1/rate));phase=now%24
            base=rng.choice([80,350,1000],p=[.3,.3,.4]) if 5<=phase<19 else rng.choice([80,250,700],p=[.6,.3,.1])
            self.arrivals.append(now);self.work.append(float(np.clip(rng.lognormal(math.log(base),.25),25,1400)))
        self.faults=[[] for _ in range(5)]
        if category!='unequal_capacity':
            worker=int(rng.integers(5))
            for period in range(int(now/24)+1):
                self.faults[worker].append((period*24+float(rng.uniform(7,10)),period*24+float(rng.uniform(15,18)),float(rng.uniform(2.5,4.5))))
        self.rpc=rng.uniform(.0005,.004,(length,5));self.overhead=rng.uniform(.0005,.003,(length,5));self.reply=rng.uniform(.0005,.003,(length,5))
        self.ticks=[]
        for _ in range(5):
            at=float(rng.uniform(0,.1));ticks=[]
            while at<now+30:ticks.append(at);at+=float(rng.uniform(.075,.14))
            self.ticks.append(ticks)
        self.history=[]
        for i,at in enumerate(self.arrivals):
            left=int(np.searchsorted(self.arrivals,at-2,side='left'));past=self.work[left:i+1]
            self.history.append({'rate':len(past)/2,'mean_work_ms':float(np.mean(past)),'std_work_ms':float(np.std(past))})
        self.reset_state()
    def reset_state(self):
        self.index=0;self.slots=[[0.0]*c for c in self.capacities];self.jobs=[[] for _ in range(5)]
        self.events=[];self.event_id=0;self.ratio=[1.0]*5;self.fast=[1.0]*5;self.slow=[1.0]*5;self.variance=[0.0]*5;self.sample_at=[0.0]*5
        self.snapshots=[{'timestamp':-1,'capacity':self.capacities[i],'active':[],'queued_work_ms':[]} for i in range(5)]
        self.tick_index=[0]*5;self.tick_heap=[(self.ticks[i][0],i) for i in range(5)];heapq.heapify(self.tick_heap)
        self.rewards=[];self.latencies=[];self.failures=0;self.actions=Counter();self.estimates=[]
    def clone(self):
        other=copy.copy(self)
        for name in ['slots','jobs']:setattr(other,name,[list(x) for x in getattr(self,name)])
        for name in ['events','ratio','fast','slow','variance','sample_at','snapshots','tick_index','tick_heap']:setattr(other,name,list(getattr(self,name)))
        other.rewards=[];other.latencies=[];other.actions=Counter();other.failures=0
        return other
    def process_events(self,until):
        while self.events and self.events[0][0]<=until:
            end,_,w,sample=heapq.heappop(self.events)
            self.variance[w]=.9*self.variance[w]+.1*(sample-self.ratio[w])**2
            self.ratio[w]=.8*self.ratio[w]+.2*sample;self.fast[w]=.5*self.fast[w]+.5*sample;self.slow[w]=.95*self.slow[w]+.05*sample;self.sample_at[w]=end
    def snapshot(self,tick,w):
        self.jobs[w]=[j for j in self.jobs[w] if j['finish']>tick]
        jobs=[j for j in self.jobs[w] if j['admission']<=tick]
        active=[j for j in jobs if j['start']<=tick];queued=[j for j in jobs if j['start']>tick]
        overdue=max([1.0]+[(tick-j['start'])*1000/max(20,j['work_ms']) for j in active])
        self.snapshots[w]={'timestamp':tick,'capacity':self.capacities[w],
          'active':[{'work_ms':j['work_ms'],'elapsed_ms':max(0,(tick-j['start'])*1000)} for j in active],
          'queued_work_ms':[j['work_ms'] for j in queued],'pending':len(jobs),'nominal_work_ms':sum(j['work_ms'] for j in jobs),
          'oldest_wait_ms':max([0.0]+[(tick-j['admission'])*1000 for j in queued]),'service_ratio':self.ratio[w],
          'service_fast':self.fast[w],'service_slow':self.slow[w],'service_variance':self.variance[w],
          'sample_age_s':max(0,tick-self.sample_at[w]),'overdue_ratio':min(8,overdue),'errors':0}
    def state(self):
        if self.index>=self.length:return [0.0]*90
        now=self.arrivals[self.index]
        while self.tick_heap and self.tick_heap[0][0]<=now:
            tick,w=heapq.heappop(self.tick_heap);self.process_events(tick);self.snapshot(tick,w)
            self.tick_index[w]+=1;at=self.tick_index[w]
            if at<len(self.ticks[w]):heapq.heappush(self.tick_heap,(self.ticks[w][at],w))
        self.process_events(now)
        traffic=self.history[self.index]
        state=[];self.estimates=[]
        for w in range(5):
            local=[{'work_ms':j['work_ms'],'admitted_at':j['arrival']} for j in self.jobs[w] if j['arrival']<=now<min(j['finish']+j['reply'],j['arrival']+5)]
            features,estimate=common.encode_worker(self.snapshots[w],local,self.work[self.index],now,traffic)
            state.extend(features);self.estimates.append(estimate)
        return state
    def heuristic(self,cursor=0):
        values=[x['heuristic_cost_ms'] for x in self.estimates];minimum=min(values)
        return next((cursor+k)%5 for k in range(5) if values[(cursor+k)%5]<=minimum+1e-7)
    def step(self,action):
        i=self.index;now=self.arrivals[i];work=self.work[i];admission=now+float(self.rpc[i,action])
        start=max(admission,heapq.heappop(self.slots[action]));factor=self.base[action]
        for low,high,multiplier in self.faults[action]:
            if low<=start<high:factor*=multiplier
        finish=start+work*factor/1000+float(self.overhead[i,action]);heapq.heappush(self.slots[action],finish)
        self.jobs[action].append({'arrival':now,'admission':admission,'work_ms':work,'start':start,'finish':finish,'reply':float(self.reply[i,action])})
        self.event_id+=1;heapq.heappush(self.events,(finish,self.event_id,action,min(8,(finish-start)*1000/work)))
        latency=(finish+float(self.reply[i,action])-now)*1000;success=latency<=5000;observed=min(5000,latency)
        reward=common.reward(observed,success);self.actions[action]+=1;self.failures+=not success
        self.latencies.append(observed);self.rewards.append(reward);self.index+=1
        return self.state(),reward,self.index==self.length
