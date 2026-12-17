import json
import urllib.request
import urllib.error
from pathlib import Path

for port in [18700,18701,18702,13700,19790]:
    with urllib.request.urlopen(f"http://localhost:{port}/",timeout=10) as page:
        print(port,page.status,page.geturl())
        if port in (18700,18701):
            assert b'View result' in page.read()
        if port==18702:
            assert b'Start four trials' in page.read()
for port in [18700,18701]:
    for code in ['2026','0000']:
        request=urllib.request.Request(f"http://localhost:{port}/result",
            data=json.dumps({"roll":"CS0001","code":code}).encode(),
            headers={"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(request,timeout=10) as response:
                record=json.load(response)
                assert code=='2026' and record['name']=='Aarav Rao' and len(record['scores'])==6
        except urllib.error.HTTPError as e:
            assert e.code==403 and code=='0000'
print("All portal checks passed")
