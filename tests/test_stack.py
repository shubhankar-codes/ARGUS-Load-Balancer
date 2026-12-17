"""Run with: python -m unittest discover -s tests -v (Redis on localhost:16379)."""
import asyncio
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import json
import common
import unittest
from unittest.mock import patch

import httpx
import redis
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('REDIS_URL', 'redis://localhost:16379/15')
os.environ['SERVER_ID'] = '1'
os.environ['MODEL_PATH'] = str(Path(tempfile.gettempdir()) / 'argus-test-no-checkpoint.pt')

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

backend = load('worker', 'backend/main.py')
agent = load('agent', 'gpu_agent/main.py')
router = load('router', 'router/main.py')
OriginalClient = httpx.AsyncClient

class StackTests(unittest.TestCase):
    def test_backend_telemetry_and_validation(self):
        with TestClient(backend.app) as client:
            self.assertEqual(client.get('/health').status_code, 200)
            result = client.post('/process', json={'request_id':'demo', 'work_ms':10})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['server'], '1')
            self.assertGreaterEqual(result.json()['latency_ms'], 9)
            self.assertEqual(client.post('/process', json={'work_ms':-1}).status_code, 422)
            self.assertIn('request_latency_seconds_count', client.get('/metrics').text)
            store = redis.Redis.from_url(os.environ['REDIS_URL'])
            self.assertIsNotNone(store.get('server:1:cpu'))
            self.assertGreater(store.ttl('server:1:cpu'), 0)
            store.close()

    def test_agent_state_validation_and_replay_ingestion(self):
        with TestClient(agent.app) as client:
            state=[0.1]*90
            with patch.object(agent.agent,'select_action',return_value=2) as choose:
                self.assertEqual(client.post('/predict',json={'state':state}).json()['action'],2)
                choose.assert_called_once_with(state)
            before=agent.agent.observations
            self.assertEqual(client.post('/train',json={'state':state,'action':0,'reward':.5,'next_state':[.2]*90}).status_code,200)
            self.assertEqual(agent.agent.observations,before+1)
            self.assertEqual(client.post('/predict',json={'state':[0]*25}).status_code,422)
            self.assertEqual(client.post('/predict',json={'state':[-1]*90}).status_code,422)

    def test_router_to_real_agent_and_backend(self):
        async def dispatch(request):
            app = agent.app if request.url.host == 'gpu-agent' else backend.app
            async with OriginalClient(transport=httpx.ASGITransport(app=app), base_url=str(request.url)) as client:
                return await client.request(request.method, str(request.url), content=request.content, headers=request.headers)
        def routed_client(*args, **kwargs):
            return OriginalClient(*args, transport=httpx.MockTransport(dispatch), **kwargs)
        with patch.object(httpx,'AsyncClient',side_effect=routed_client):
            with TestClient(backend.app), TestClient(router.app) as client:
                with patch.object(agent.agent,'select_action',return_value=0):
                    result = client.post('/process',json={'request_id':'through-router','work_ms':10})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['request_id'],'through-router')
            self.assertEqual(router.SERVER_URLS,[f'http://server{i}:8000' for i in range(1,6)])

    def test_training_failure_keeps_successful_response(self):
        async def dispatch(request):
            if request.url.path == '/train':
                raise httpx.ConnectError('training unavailable', request=request)
            if request.url.path == '/predict':
                return httpx.Response(200,json={'action':0})
            return httpx.Response(200,json={'status':'ok','server':'1'})
        def routed_client(*args, **kwargs):
            return OriginalClient(*args,transport=httpx.MockTransport(dispatch),**kwargs)
        with patch.object(httpx,'AsyncClient',side_effect=routed_client):
            with TestClient(router.app) as client:
                self.assertEqual(client.post('/process',json={}).status_code,200)


    def test_baselines_and_least_connections_reservations(self):
        router.rr_cursor = router.lc_cursor = 0
        router.inflight[:] = [0]*5
        self.assertEqual([router.choose_baseline('round_robin') for _ in range(10)],list(range(5))*2)
        router.inflight[:] = [3,2,0,4,1]
        self.assertEqual(router.choose_baseline('least_connections'),2)
        router.inflight[:] = [0]*5
        router.lc_cursor=0
        self.assertEqual([router.choose_baseline('least_connections') for _ in range(5)],list(range(5)))
        router.inflight[:] = [0]*5

    def test_frozen_model_does_not_train_or_explore(self):
        with TestClient(agent.app) as client:
            before=client.get('/stats').json()
            client.post('/evaluation',json={'enabled':True})
            try:
                payload={'state':[0.1]*90}
                with patch.object(agent.agent,'select_action',return_value=0) as choose:
                    client.post('/predict',json=payload)
                    choose.assert_called_once_with([0.1]*90,explore=False)
                result=client.post('/train',json={'state':[0.1]*90,'action':0,'reward':0.5,'next_state':[0.2]*90})
                self.assertEqual(result.status_code,409)
                after=client.get('/stats').json()
                self.assertEqual(before['model_sha256'],after['model_sha256'])
                self.assertEqual(before['total_updates'],after['total_updates'])
            finally:
                client.post('/evaluation',json={'enabled':False})


    def test_reward_distinguishes_slow_requests_and_failures(self):
        values=[router.compute_reward(ms,True) for ms in [50,100,600,1800,5000]]
        self.assertTrue(all(a>b for a,b in zip(values,values[1:])))
        self.assertAlmostEqual(router.compute_reward(5000,True)-router.compute_reward(5000,False),5.0)

    def test_replay_warmup_and_real_minibatch_update(self):
        candidate=agent.DQNAgent(seed=17,batch_size=8,warmup=8,train_every=1)
        import torch
        before={key:value.clone() for key,value in candidate.q_net.state_dict().items()}
        for index in range(7):
            self.assertIsNone(candidate.train([0.1]*90,index%5,0.5,[0.2]*90))
        self.assertEqual(candidate.steps,0)
        loss=candidate.train([0.1]*90,2,0.5,[0.2]*90,done=True)
        self.assertIsInstance(loss,float)
        self.assertEqual(candidate.steps,1)
        self.assertEqual(len(candidate.replay),8)
        self.assertTrue(any(not torch.equal(before[key],value) for key,value in candidate.q_net.state_dict().items()))

    def test_network_is_equivariant_to_worker_permutation(self):
        import torch
        network=agent.QNetwork()
        state=torch.arange(90,dtype=torch.float32).reshape(1,5,18)/40
        permutation=[3,0,4,1,2]
        with torch.no_grad():
            expected=network(state.reshape(1,90))[:,permutation]
            actual=network(state[:,permutation,:].reshape(1,90))
        self.assertTrue(torch.allclose(expected,actual,atol=1e-6))

    def test_remote_abandoned_work_remains_visible(self):
        now=time.time()
        empty={'timestamp':now,'capacity':2,'pending':0,'nominal_work_ms':0,'service_ratio':1,'sample_age_s':0,'overdue_ratio':1}
        queued={**empty,'pending':8,'nominal_work_ms':4000,'oldest_wait_ms':900}
        first,_=common.encode_worker(empty,[],600,now)
        busy,_=common.encode_worker(queued,[],600,now)
        self.assertGreater(busy[0],first[0])
        self.assertGreater(busy[1],first[1])
        self.assertGreater(busy[7],first[7])

    def test_local_new_reservations_cover_telemetry_lag(self):
        now=time.time()
        observation={'timestamp':now-.1,'capacity':1,'pending':0,'nominal_work_ms':0,'service_ratio':1,'overdue_ratio':1}
        _,estimated=common.encode_worker(observation,[{'work_ms':600,'admitted_at':now}],100,now)
        self.assertEqual(estimated['pending'],1)
        self.assertEqual(estimated['nominal_work_ms'],600)

    def test_capacity_and_speed_are_physical_costs(self):
        now=time.time()
        observation={'timestamp':now,'capacity':1,'pending':3,'nominal_work_ms':1800,'service_ratio':1,'overdue_ratio':1}
        low,_=common.encode_worker(observation,[],600,now)
        high,_=common.encode_worker({**observation,'capacity':4},[],600,now)
        self.assertLess(high[0],low[0]);self.assertLess(high[4],low[4])
        slow,_=common.encode_worker({**observation,'service_ratio':4,'sample_age_s':0},[],600,now)
        self.assertGreater(slow[0],low[0]);self.assertGreater(slow[3],low[3])

    def test_stale_speed_recovers_without_erasing_overdue_evidence(self):
        now=time.time()
        old={'timestamp':now,'service_ratio':4,'sample_age_s':20,'overdue_ratio':1}
        self.assertAlmostEqual(common.effective_speed(old,now),1)
        self.assertGreaterEqual(common.effective_speed({**old,'overdue_ratio':3},now),3)

    def test_zero_residual_preserves_heuristic_ranking(self):
        import torch
        network=agent.QNetwork()
        features=[];costs=[];now=time.time()
        for index in range(5):
            row,estimate=common.encode_worker({'timestamp':now,'capacity':index%3+1,'pending':index+1,
                 'nominal_work_ms':500*(index+1),'service_ratio':1,'overdue_ratio':1},[],300,now)
            features.extend(row);costs.append(estimate['heuristic_cost_ms'])
        with torch.no_grad():action=int(network(torch.tensor(features).reshape(1,90)).argmax(1))
        self.assertEqual(action,min(range(5),key=lambda i:costs[i]))

    def test_context_can_change_relative_action_scores(self):
        import torch
        network=agent.QNetwork()
        with torch.no_grad():network.heads[0][-1].weight.fill_(.05)
        state=(torch.arange(90,dtype=torch.float32)/40+.1).reshape(1,90).requires_grad_()
        q=network(state);gradient=torch.autograd.grad(q[0,0]-q[0,1],state)[0]
        self.assertGreater(float(gradient[0,72:].abs().sum()),1e-7)

    def test_counterfactual_training_consumes_all_five_actions(self):
        candidate=agent.DQNAgent(seed=21,batch_size=4,warmup=4,train_every=1)
        for _ in range(4):
            candidate.train_all([.2]*90,[-1,-2,-3,-4,-5],[[.3]*90]*5,True)
        self.assertEqual(candidate.observations,4)
        self.assertEqual(candidate.branch_samples,20)
        self.assertIsInstance(candidate.last_loss,float)

    def test_fast_service_is_not_clamped_to_normal_speed(self):
        obs={'timestamp':100,'service_fast':.6,'service_slow':.6,'sample_age_s':0,'overdue_ratio':1}
        self.assertAlmostEqual(common.effective_speed(obs,100),.6)

    def test_active_progress_removes_identical_state_alias(self):
        obs={'timestamp':100,'capacity':1,'active':[{'work_ms':1000,'elapsed_ms':0}],
             'queued_work_ms':[],'service_ratio':1,'overdue_ratio':1}
        a,first=common.encode_worker(obs,[],200,100)
        b,last=common.encode_worker({**obs,'active':[{'work_ms':1000,'elapsed_ms':900}]},[],200,100)
        self.assertNotEqual(a,b)
        self.assertAlmostEqual(first['heuristic_cost_ms'],1200)
        self.assertAlmostEqual(last['heuristic_cost_ms'],300)

    def test_unique_guard_skips_unnecessary_agent_call(self):
        saved=list(router.latest_estimates)
        router.latest_estimates[:]=[{'heuristic_cost_ms':80}]+[{'heuristic_cost_ms':2000}]*4
        async def dispatch(request):
            self.assertNotEqual(request.url.path,'/predict')
            return httpx.Response(200,json={'status':'ok','server':'1'})
        def routed_client(*args,**kwargs):return OriginalClient(*args,transport=httpx.MockTransport(dispatch),**kwargs)
        try:
            with patch.object(httpx,'AsyncClient',side_effect=routed_client), patch.object(router,'build_state',return_value=[.2]*90):
                with TestClient(router.app) as client:
                    result=client.post('/process?learn=false',json={'work_ms':80})
                    self.assertEqual(result.status_code,200)
                    self.assertEqual(result.headers['X-ARGUS-Mode'],'heuristic_unique')
        finally:router.latest_estimates[:]=saved

    def test_argus_tie_cursor_follows_actual_route(self):
        async def dispatch(request):
            if request.url.path=='/predict':return httpx.Response(200,json={'action':2,'evaluation_mode':True})
            return httpx.Response(200,json={'status':'ok','server':'3'})
        def routed_client(*args,**kwargs):return OriginalClient(*args,transport=httpx.MockTransport(dispatch),**kwargs)
        with patch.object(httpx,'AsyncClient',side_effect=routed_client), patch.object(router,'build_state',return_value=[.2]*90), patch.object(router,'choose_telemetry_heuristic',return_value=0), patch.object(router,'latest_estimates',[{'heuristic_cost_ms':100} for _ in range(5)]):
            with TestClient(router.app) as client:
                result=client.post('/process?learn=true',json={'work_ms':80})
                self.assertEqual(result.status_code,200)
                self.assertEqual(router.aware_cursor,3)

    def test_policy_guard_and_confident_intervention(self):
        import torch,math
        candidate=agent.DQNAgent(seed=11)
        state=[0.0]*90
        for w in range(5):state[w*18+3]=math.log1p((80 if w==0 else 81 if w==1 else 2000)/250)
        # A large learned score cannot select a physically much worse worker.
        with patch.object(candidate.q_net,'all_q',return_value=torch.tensor([[[0.,0.,20.,30.,40.]]*5])):
            self.assertEqual(candidate.decide(state,0),0)
        # Disagreeing heads suppress an uncertain correction.
        q=torch.zeros(1,5,5);q[0,:,1]=torch.tensor([10.,-10.,10.,-10.,10.])
        with patch.object(candidate.q_net,'all_q',return_value=q):self.assertEqual(candidate.decide(state,0),0)
        q=torch.zeros(1,5,5);q[0,:,1]=.3
        with patch.object(candidate.q_net,'all_q',return_value=q):self.assertEqual(candidate.decide(state,0),1)
        self.assertEqual(candidate.last_decision['reason'],'learned')

    def test_observation_has_measured_values_not_schedule(self):
        with TestClient(backend.app) as client:
            client.post('/process',json={'work_ms':20})
            client.portal.call(backend.publish)
            store=redis.Redis.from_url(os.environ['REDIS_URL'])
            observation=json.loads(store.get('server:1:observation'))
            store.close()
            self.assertIn('capacity',observation);self.assertIn('service_ratio',observation)
            self.assertNotIn('slowdowns',observation);self.assertNotIn('current_factor',observation)
            self.assertNotIn('scenario',observation);self.assertNotIn('epoch',observation)

    def test_profile_interval_and_capacity_validation(self):
        with TestClient(backend.app) as client:
            self.assertEqual(client.post('/benchmark/profile',json={'workers':0}).status_code,422)
            self.assertEqual(client.post('/benchmark/profile',json={'workers':2,'slowdowns':[{'start_s':22,'end_s':12,'multiplier':4}]}).status_code,422)

    def test_slowdown_wall_clock_boundaries(self):
        original=dict(backend.profile)
        with TestClient(backend.app) as client:
            try:
                result=client.post('/benchmark/profile',json={'scenario':'temporary_slowdown','workers':2,'epoch':1000,'slowdowns':[{'start_s':12,'end_s':22,'multiplier':4}]})
                self.assertEqual(result.status_code,200)
                self.assertEqual(backend.service_factor(1011.99),1)
                self.assertEqual(backend.service_factor(1012),4)
                self.assertEqual(backend.service_factor(1021.99),4)
                self.assertEqual(backend.service_factor(1022),1)
            finally:
                self.assertEqual(client.post('/benchmark/profile',json=original).status_code,200)

    def test_capacity_really_changes_worker_concurrency(self):
        original=dict(backend.profile)
        async def pair():
            async with OriginalClient(transport=httpx.ASGITransport(app=backend.app),base_url='http://test') as client:
                responses=await asyncio.gather(*[client.post('/process',json={'work_ms':80}) for _ in range(2)])
                return [response.json() for response in responses]
        with TestClient(backend.app) as client:
            try:
                client.post('/benchmark/profile',json={'workers':1})
                serial=client.portal.call(pair)
                self.assertGreater(max(row['latency_ms']-row['service_ms'] for row in serial),60)
                self.assertEqual({row['worker_capacity'] for row in serial},{1})
                client.post('/benchmark/profile',json={'workers':2})
                parallel=client.portal.call(pair)
                self.assertLess(max(row['latency_ms']-row['service_ms'] for row in parallel),60)
                self.assertEqual({row['worker_capacity'] for row in parallel},{2})
            finally:
                client.post('/benchmark/profile',json=original)

    def test_capacity_cannot_change_while_busy(self):
        original=dict(backend.profile)
        async def during_request():
            task=asyncio.create_task(backend.process(backend.Job(work_ms=80)))
            await asyncio.sleep(.01)
            async with OriginalClient(transport=httpx.ASGITransport(app=backend.app),base_url='http://test') as client:
                response=await client.post('/benchmark/profile',json={'workers':4})
            await task
            return response.status_code
        with TestClient(backend.app) as client:
            try:self.assertEqual(client.portal.call(during_request),409)
            finally:client.post('/benchmark/profile',json=original)

    def test_scenario_result_request_accounting(self):
        payload={'scenario':'combined','policy':'argus','trial':1,'p50_ms':100,'p95_ms':100,'p99_ms':100,'successful_throughput':1,'success':1,'failed':0,'server_counts':{'1':0}}
        with TestClient(router.app) as client:
            self.assertEqual(client.post('/benchmark/scenario-results',json=payload).status_code,422)
            payload['server_counts']={'1':1}
            self.assertEqual(client.post('/benchmark/scenario-results',json=payload).status_code,200)

    def test_scenario_is_not_an_input_to_the_frozen_policy(self):
        import json
        payloads=[]
        async def dispatch(request):
            if request.url.path=='/predict':
                payloads.append(json.loads(request.content))
                return httpx.Response(200,json={'action':0,'evaluation_mode':True})
            return httpx.Response(200,json={'status':'ok','server':'1'})
        def routed_client(*args,**kwargs):
            return OriginalClient(*args,transport=httpx.MockTransport(dispatch),**kwargs)
        with patch.object(httpx,'AsyncClient',side_effect=routed_client):
            with patch.object(router,'build_state',return_value=[.2]*90), patch.object(router,'choose_telemetry_heuristic',return_value=0), patch.object(router,'latest_estimates',[{'heuristic_cost_ms':100} for _ in range(5)]):
              with TestClient(router.app) as client:
                for scenario in ['unequal_capacity','temporary_slowdown','combined']:
                    self.assertEqual(client.post('/process?learn=false&scenario='+scenario,json={'work_ms':600}).status_code,200)
        self.assertEqual(len(payloads),3)
        self.assertEqual(payloads[0],payloads[1])
        self.assertEqual(payloads[1],payloads[2])
        self.assertNotIn('scenario',payloads[0])
        self.assertNotIn('capacity',payloads[0])

if __name__ == '__main__':
    unittest.main()
