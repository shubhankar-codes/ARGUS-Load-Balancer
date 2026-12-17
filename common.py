"""V5 causal observations shared by routing, simulation and the strengthened control."""
import heapq,math
FEATURES=18
SCHEMA='argus-v5-risk-90'

def effective_speed(observation,now):
    age=max(0.0,float(observation.get('sample_age_s',0))+max(0,now-float(observation.get('timestamp',now))))
    fast=float(observation.get('service_fast',observation.get('service_ratio',1)))
    slow=float(observation.get('service_slow',observation.get('service_ratio',1)))
    sample=.7*fast+.3*slow
    remembered=1+(sample-1)*math.exp(-max(0,age-1)/3)
    if age>12:remembered=1.0
    overrun=float(observation.get('overdue_ratio',1))
    # An absence of overrun is not evidence that a faster worker has speed factor >=1.
    if overrun>1.05:remembered=max(remembered,overrun*1.15)
    return min(8,max(.25,remembered))

def encode_worker(observation,reservations,work_ms,now,traffic=None):
    capacity=max(1,int(observation.get('capacity',1)));timestamp=float(observation.get('timestamp',now))
    age=max(0,now-timestamp);speed=effective_speed(observation,now)
    new=[r for r in reservations if r['admitted_at']>timestamp]
    if 'active' in observation:
        active=list(observation['active']);queued=list(observation.get('queued_work_ms',[]))
    else:
        # Conservative compatibility for unavailable/old observations, not a learned fallback policy.
        count=max(0,int(observation.get('pending',0)));average=float(observation.get('nominal_work_ms',0))/max(1,count)
        active=[{'work_ms':average,'elapsed_ms':0} for _ in range(min(count,capacity))]
        queued=[average]*max(0,count-capacity)
    queued.extend(r['work_ms'] for r in new)
    missing=max(0,len(reservations)-len(active)-len(queued))
    average=sum(r['work_ms'] for r in reservations)/max(1,len(reservations))
    queued.extend([average]*missing)
    if age>2:
        queued.extend([2000]*capacity*4);speed=max(speed,2)
    active=active[:capacity]
    slots=[max(0,float(j['work_ms'])*speed-float(j['elapsed_ms'])-min(age,2)*1000) for j in active]
    slots.extend([0.0]*(capacity-len(slots)));heapq.heapify(slots)
    for work in queued:heapq.heappush(slots,heapq.heappop(slots)+float(work)*speed)
    wait=max(0,slots[0]);finish=wait+work_ms*speed
    pending=len(active)+len(queued);nominal=sum(float(j['work_ms']) for j in active)+sum(queued)
    errors=min(1,max(0,float(observation.get('errors',0))))
    oldest=max(0,float(observation.get('oldest_wait_ms',0)))
    progress=sum(min(4,(float(j['elapsed_ms'])+min(age,2)*1000)/max(20,float(j['work_ms']))) for j in active)/max(1,len(active))
    traffic=traffic or {}
    values=[math.log1p(wait/250),math.log1p(len(queued)/capacity),len(active)/capacity,
            math.log1p(work_ms*speed/250),1/capacity,
            math.log1p(max(0,float(observation.get('overdue_ratio',1))-1)),errors,math.log1p(oldest/250),
            math.log1p(max(.25,float(observation.get('service_fast',observation.get('service_ratio',1))))),
            math.log1p(max(.25,float(observation.get('service_slow',observation.get('service_ratio',1))))),
            min(12,max(0,float(observation.get('sample_age_s',0))+age))/12,
            math.log1p(max(0,float(observation.get('service_variance',0)))**.5),progress/4,
            math.log1p(sum(queued)/capacity/250),math.log1p(max(0,traffic.get('rate',0))/10),
            math.log1p(max(0,traffic.get('mean_work_ms',0))/250),math.log1p(max(0,traffic.get('std_work_ms',0))/250),
            math.log1p(work_ms/250)]
    return values,{'capacity':capacity,'pending':pending,'nominal_work_ms':nominal,'speed':speed,
                   'heuristic_cost_ms':finish,'projected_wait_ms':wait}

def reward(latency_ms,success):
    seconds=min(5000,max(0,latency_ms))/1000
    return -seconds-.15*seconds*seconds-(0 if success else 5)
