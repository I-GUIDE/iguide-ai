import json, logging, sys, time, collections
from deepseek_harness import DeepSeekHarness
logging.basicConfig(level=logging.INFO)
S = sys.argv[1]  # a working directory holding patch.cordis.yml, work/ and dshhome/
t0 = time.time()
kinds = collections.Counter()
interesting = []
def on_note(n):
    d = {"method": n.method, "payload": n.payload}
    s = json.dumps(d, default=str)
    ev = n.payload.get("event") if isinstance(n.payload.get("event"), dict) else {}
    k = n.method + ":" + str(ev.get("type", ""))
    kinds[k] += 1
    if ("tool/call" in s or "tool/result" in s) and len(interesting) < 6:
        interesting.append(s[:900])
with DeepSeekHarness(dsh_home=f"{S}/dshhome", cwd=f"{S}/work", provider="fake", model="fake-model",
                     patches=(f"{S}/patch.cordis.yml",), initialize_timeout_seconds=120) as h:
    print("init+start", round(time.time() - t0, 1), "s")
    r = h.run("Show me Champaign County, IL on the map.", session_id="spike-001", on_notification=on_note)
print("total", round(time.time() - t0, 1), "s")
print("finish_reason:", r.finish_reason)
print("final_response:", r.final_response)
print("root events:", collections.Counter(e.get("type") if isinstance(e, dict) else type(e).__name__ for e in r.events))
print("notification kinds:", dict(kinds))
for s in interesting: print("---", s)
