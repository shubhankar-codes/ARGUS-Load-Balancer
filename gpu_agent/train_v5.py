"""Eight-step counterfactual ensemble Double DQN; HTTP test files are absent from image."""
import argparse,json,time,statistics
import numpy as np
import main
from simulator_v5 import QueueEnvironment

CATEGORIES=['unequal_capacity','temporary_slowdown','combined']
def evaluate(agent):
    result={};rng=agent.rng.getstate()
    for policy in ['argus','telemetry_heuristic','least_connections','round_robin']:
        cases=[]
        for offset,seed in enumerate(range(850001,850013)):
            category=CATEGORIES[offset//4];env=QueueEnvironment(seed,300,category);cursor=0;accepted=0
            while env.index<env.length:
                state=env.state();h=env.heuristic(cursor)
                if policy=='argus':
                    action=agent.select_action(state,False,baseline_action=h);accepted+=agent.last_decision['reason']=='learned'
                elif policy=='telemetry_heuristic':action=h
                elif policy=='round_robin':action=env.index%5
                else:
                    now=env.arrivals[env.index]
                    counts=[sum(j['arrival']<=now<min(j['finish']+j['reply'],j['arrival']+5) for j in jobs) for jobs in env.jobs]
                    action=next((cursor+k)%5 for k in range(5) if counts[(cursor+k)%5]==min(counts))
                cursor=(action+1)%5;env.step(action)
            cases.append({'seed':seed,'category':category,'mean_cost':-float(np.mean(env.rewards)),
                          'p95_ms':float(np.quantile(env.latencies,.95)),'failures':env.failures,'interventions':accepted})
        result[policy]={'mean_case_cost':statistics.mean(x['mean_cost'] for x in cases),
                        'mean_case_p95_ms':statistics.mean(x['p95_ms'] for x in cases),
                        'failures':sum(x['failures'] for x in cases),'interventions':sum(x['interventions'] for x in cases),'cases':cases}
    agent.rng.setstate(rng);return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--decisions',type=int,default=40000)
    parser.add_argument('--output',required=True);parser.add_argument('--report',required=True)
    args=parser.parse_args();agent=main.DQNAgent(seed=810001);started=time.monotonic();candidates=[];episode=0
    initial=evaluate(agent);best=initial['argus']['mean_case_cost'];selected=0
    def save_selected(scores,kind):
        agent.training_metadata={'stage':'v5_observable_nstep_ensemble_double_dqn','training_seed_range':[810001,810001+max(0,episode-1)],
          'validation_seeds':list(range(850001,850013)),'selected_decisions':agent.observations,'counterfactual_branches':agent.branch_samples,
          'horizon':8,'gamma':agent.gamma,'selection':'minimum matched-family validation cost, no category >3% worse, failure guard; zero-residual baseline eligible',
          'selected_kind':kind,'validation':scores,'http_test_files_loaded':False,'independent_telemetry_phases_and_jitter':True}
        agent.save(args.output)
    save_selected(initial,'initial_heuristic_guard')
    print('INITIAL '+json.dumps({p:{k:v[k] for k in ['mean_case_cost','mean_case_p95_ms','failures','interventions']} for p,v in initial.items()}),flush=True)
    while agent.observations<args.decisions:
        env=QueueEnvironment(810001+episode);episode+=1;cursor=0
        while env.index<env.length and agent.observations<args.decisions:
            state=env.state();h=env.heuristic(cursor);action=agent.select_action(state,True,baseline_action=h)
            returns=[];following=[];next_env=None;discount=0
            for candidate in range(5):
                branch=env.clone();next_state,reward,done=branch.step(candidate)
                if candidate==action:next_env=branch.clone()
                total=reward;steps=1;branch_cursor=(candidate+1)%5
                while steps<8 and not done:
                    branch.state();choice=branch.heuristic(branch_cursor);branch_cursor=(choice+1)%5
                    next_state,reward,done=branch.step(choice);total+=agent.gamma**steps*reward;steps+=1
                returns.append(total);following.append(next_state);discount=0 if done else agent.gamma**steps
            agent.train_all(state,returns,following,discount=discount);env=next_env;cursor=(action+1)%5
        if agent.observations%2500==0:print('PROGRESS '+json.dumps({'decisions':agent.observations,'branches':agent.branch_samples,'seconds':time.monotonic()-started,'loss':agent.last_loss}),flush=True)
        if agent.observations%5000==0 or agent.observations==args.decisions:
            scores=evaluate(agent);ratios=[]
            for category in CATEGORIES:
                a=statistics.mean(x['mean_cost'] for x in scores['argus']['cases'] if x['category']==category)
                b=statistics.mean(x['mean_cost'] for x in scores['telemetry_heuristic']['cases'] if x['category']==category);ratios.append(a/b)
            eligible=max(ratios)<=1.03 and scores['argus']['failures']<=scores['telemetry_heuristic']['failures']+2
            item={'decisions':agent.observations,'updates':agent.steps,'eligible':eligible,'category_cost_ratios':ratios,'validation':scores};candidates.append(item)
            print('VALIDATION '+json.dumps({'decisions':agent.observations,'eligible':eligible,'ratios':ratios,'scores':{p:{k:v[k] for k in ['mean_case_cost','mean_case_p95_ms','failures','interventions']} for p,v in scores.items()}}),flush=True)
            if eligible and scores['argus']['mean_case_cost']<best:
                best=scores['argus']['mean_case_cost'];selected=agent.observations;save_selected(scores,'learned_ensemble')
    with open(args.report,'w') as f:json.dump({'budget_decisions':args.decisions,'branches':agent.branch_samples,'seconds':time.monotonic()-started,
      'initial_heuristic_guard':initial,'candidates':candidates,'selected_decisions':selected,'best_cost':best},f,indent=2)
    print('COMPLETE '+json.dumps({'selected_decisions':selected,'cost':best,'seconds':time.monotonic()-started}),flush=True)
