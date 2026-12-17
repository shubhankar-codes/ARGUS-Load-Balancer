import httpx
import time

with httpx.Client() as c:
    for host in ["gateway:8000","nginx"]:
        assert c.get(f"http://{host}/").status_code==200
        assert c.post(f"http://{host}/result",json={"roll":"CS0001","code":"0000"}).status_code==403
        assert c.post(f"http://{host}/result",json={"roll":"CS0013","code":"2026"}).json()['passed'] is False
    url="http://gateway:8000/health"
    assert c.get(url).json()['ready']==[1,2]
    c.post('http://w2:8100/power/0').raise_for_status()
    observed=[]
    for i in range(55):
        ready=c.get(url).json()['ready']
        if not observed or ready!=observed[-1]:
            observed.append(ready)
        if 2 not in ready:
            assert c.post("http://gateway:8000/result",json={"roll":"CS0001","code":"2026"}).json()['worker']!='w2'
        if len(observed)>=2 and ready==[1,2]:
            break
        time.sleep(.2)
    print('Worker recovery:',observed)
    assert any(2 not in r for r in observed) and observed[-1]==[1,2]
