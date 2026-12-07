from collections import Counter

from fastapi import FastAPI, Response

app = FastAPI(openapi_url=None)
attempts = Counter()


@app.post("/{scenario}")
async def receive(scenario: str, payload: dict):
    event_id = payload["event_id"]
    attempts[event_id] += 1
    count = attempts[event_id]
    if scenario == "ok" or (scenario == "flaky" and count >= 3):
        code = 204
    elif scenario in {"fail", "flaky"}:
        code = 503
    else:
        code = 404
    print(f"attempt={count} http={code} payload={payload}", flush=True)
    return Response(status_code=code)
