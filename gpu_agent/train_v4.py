"""Counterfactual Double DQN training; never reads HTTP test traffic or faults."""
import argparse,copy,hashlib,json,time
from collections import Counter
import numpy as np
import main
from simulator_v3 import QueueEnvironment as OriginalEnvironment

class QueueEnvironment(OriginalEnvironment):
    def __init__(self,seed,length=500):
        super().__init__(seed,length)
        if self.rng.random()<.75:
            self.work=[float(np.clip(self.rng.lognormal(np.log(self.rng.choice([80,350,1000],p=[.3,.3,.4])),.25),25,1400)) for _ in range(length)]
    def clone(self):
        other=copy.copy(self)
        for name in ['slots','jobs']:setattr(other,name,[list(x) for x in getattr(self,name)])
        for name in ['ratio','sample_at','snapshots','events']:setattr(other,name,list(getattr(self,name)))
        other.rewards=[];other.latencies=[];other.actions=Counter();other.failures=0
        return other

def fingerprint(agent):
    h=hashlib.sha256()
    for name,value in sorted(agent.q_net.state_dict().items()):h.update(name.encode());h.update(value.detach().cpu().numpy().tobytes())
    return h.hexdigest()

def evaluate(agent):
    result={};rng=agent.rng.getstate()
    for policy in ['argus','telemetry_heuristic','least_connections','round_robin']:
        rewards=[];latencies=[];failures=0;per_seed=[]
        for seed in range(620001,620013):
            env=QueueEnvironment(seed,500);cursor=0
            while env.index<env.length:
                state=env.state()
                if policy=='argus':action=agent.select_action(state,False)
                elif policy=='round_robin':action=env.index%5
                else:
                    if policy=='telemetry_heuristic':values=[item['heuristic_cost_ms'] for item in env.estimates]
                    else:
                        now=env.arrivals[env.index]
                        values=[sum(job['arrival']<=now<min(job['finish'],job['arrival']+5) for job in jobs) for jobs in env.jobs]
                    minimum=min(values);action=next((cursor+k)%5 for k in range(5) if values[(cursor+k)%5]<=minimum+1e-7);cursor=(action+1)%5
                env.step(action)
            per_seed.append({'seed':seed,'mean_cost':-float(np.mean(env.rewards)),'p95_ms':float(np.quantile(env.latencies,.95)),'failures':env.failures})
            rewards.extend(env.rewards);latencies.extend(env.latencies);failures+=env.failures
        result[policy]={'mean_cost':-float(np.mean(rewards)),'mean_latency_ms':float(np.mean(latencies)),
                        'p95_ms':float(np.quantile(latencies,.95)),'failure_percent':100*failures/len(rewards),'per_seed':per_seed}
    agent.rng.setstate(rng);return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decisions',type=int,default=60000)
    parser.add_argument('--output',required=True);parser.add_argument('--report',required=True)
    args=parser.parse_args();agent=main.DQNAgent(seed=510001);started=time.monotonic();candidates=[];best=float('inf');episode=0
    # The untrained residual is recorded as an explicit no-learning ablation.
    initial=evaluate(agent);print('INITIAL '+json.dumps(initial),flush=True)
    while agent.observations<args.decisions:
        env=QueueEnvironment(510001+episode);episode+=1
        while env.index<env.length and agent.observations<args.decisions:
            state=env.state();action=agent.select_action(state,True)
            branches=[env.clone() for _ in range(5)]
            outcomes=[branch.step(a) for a,branch in enumerate(branches)]
            loss=agent.train_all(state,[x[1] for x in outcomes],[x[0] for x in outcomes],outcomes[0][2])
            env=branches[action]
        if agent.observations%5000==0:print('PROGRESS '+json.dumps({'decisions':agent.observations,'branches':agent.branch_samples,'seconds':time.monotonic()-started,'loss':agent.last_loss}),flush=True)
        if agent.observations%10000==0 or agent.observations==args.decisions:
            scores=evaluate(agent);item={'decisions':agent.observations,'updates':agent.steps,'validation':scores};candidates.append(item)
            print('VALIDATION '+json.dumps(item),flush=True)
            if scores['argus']['mean_cost']<best:
                best=scores['argus']['mean_cost'];agent.training_metadata={'stage':'counterfactual_contextual_double_dqn',
                  'training_seed_range':[510001,510001+episode-1],'validation_seeds':list(range(620001,620013)),
                  'selection_criterion':'minimum independent validation mean tail-sensitive cost','selected_decisions':agent.observations,
                  'counterfactual_branches':agent.branch_samples,'validation':scores,'test_files_loaded':False,
                  'same_features_as_telemetry_heuristic':True,'reward':'-latency_s - 0.15*latency_s^2 - 5*failure'}
                agent.save(args.output)
    report={'budget_decisions':args.decisions,'counterfactual_transitions':agent.branch_samples,'seconds':time.monotonic()-started,
            'initial_zero_residual_ablation':initial,'candidates':candidates,'best_validation_cost':best,
            'training_seed_range':[510001,510001+episode-1],'schema':main.SCHEMA}
    with open(args.report,'w') as file:json.dump(report,file,indent=2)
    print('COMPLETE '+json.dumps({'seconds':report['seconds'],'selected_cost':best}),flush=True)
