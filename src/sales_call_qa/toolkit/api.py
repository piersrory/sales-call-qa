"""The webhook VAPI calls when a call ends. It only queues the call and replies; the worker
(uv run worker) assesses it, so a restart here can't lose a call. The same app serves the
results page (web.py).

uv run uvicorn sales_call_qa.toolkit.api:app --reload --port 8001
"""

import asyncio
import hmac
import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request

from sales_call_qa.toolkit.pack import REPO_ROOT
from sales_call_qa.toolkit import web
from sales_call_qa.toolkit.pipeline import enqueue

load_dotenv(REPO_ROOT / ".env")
logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("sales_call_qa").setLevel(
    logging.INFO
)  # your own progress lines only

SECRET = os.environ["VAPI_WEBHOOK_SECRET"]

app = FastAPI()
app.include_router(web.router)


@app.post("/webhooks/vapi")
async def vapi_webhook(request: Request):
    # VAPI sends the secret as "Authorization: Bearer …" (older setups use X-Vapi-Secret)
    sent = request.headers.get("authorization", "").removeprefix("Bearer ")
    sent = sent or request.headers.get("x-vapi-secret", "")
    if not hmac.compare_digest(sent.encode(), SECRET.encode()):
        raise HTTPException(status_code=401)
    payload = await request.json()
    if payload.get("message", {}).get("type") != "end-of-call-report":
        return {}  # VAPI sends other messages too; they need no action
    # Saved before replying: once VAPI hears 200, the call is in the database, whatever
    # happens to this process. A repeat delivery of the same call is ignored
    await asyncio.to_thread(enqueue, payload)  # a database call, so off the event loop
    return {}
