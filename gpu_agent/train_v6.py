"""Fine-tune the v5 critic on fresh burst states with paired four-arrival returns."""
import json
import sys
import main
from simulator_v5 import QueueEnvironment

def fit(source, output):
    agent = main.agent
    agent.load(source)
    agent.replay.clear()
    agent.replay_cursor = 0
    agent.gate_margin = .04
    agent.training_metadata = {'stage':'v6 burst fine-tuning','parent':'v5 30000 decisions',
        'burst_guard':{'min_rate':10.0,'max_penalty_ms':25.0},
        'seeds':list(range(961001,961013)),'horizon':4}
    for seed in agent.training_metadata['seeds']:
        env = QueueEnvironment(seed,300,['unequal_capacity','temporary_slowdown','combined'][(seed-961001)%3])
        cursor = 0
        while env.index < env.length:
            state = env.state()
            baseline = env.heuristic(cursor)
            action = agent.decide(state,baseline)
            if env.history[env.index]['rate'] >= 10:
                returns, following = [], []
                for first in range(5):
                    branch = env.clone()
                    choice = first
                    total = 0
                    for step in range(4):
                        next_state,reward,done = branch.step(choice)
                        total += agent.gamma**step * reward
                        if done:
                            break
                        choice = branch.heuristic((choice+1)%5)
                    returns.append(total)
                    following.append(next_state)
                agent.train_all(state,returns,following,discount=0 if done else agent.gamma**4)
            env.step(action)
            cursor = (action+1)%5
    agent.save(output)
    print(json.dumps({'model_sha256':main.model_fingerprint(),'observations':agent.observations,
                      'updates':agent.steps,'training':agent.training_metadata}),flush=True)

if __name__ == '__main__':
    fit(*sys.argv[1:])
