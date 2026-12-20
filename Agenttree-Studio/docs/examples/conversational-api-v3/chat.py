"""Send one message and wait for the conversation to reach a decision."""

import json
import os
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE = os.environ.get("AGENTTREE_URL", "http://localhost:5173").rstrip("/") + "/api/public/v3"
KEY = os.environ["AGENTTREE_API_KEY"]


def call(path, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(BASE + path, data=body, headers={
        "Authorization": f"Bearer {KEY}",
        "Content-Type": "application/json",
    })
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        try:
            details = json.load(error).get("error", {})
        except (ValueError, AttributeError):
            details = {}
        raise SystemExit(f"HTTP {error.code} {details.get('code', '')} {details.get('request_id', '')}") from None


def main():
    prompt = sys.argv[1] if len(sys.argv) > 1 else "What is the capital of Thailand?"
    room_id = os.environ.get("AGENTTREE_CONVERSATION")
    if not room_id:
        params = {"request_id": str(uuid4())}
        if model := os.environ.get("AGENTTREE_MODEL"):
            params["assistant_model_id"] = model
        room_id = call("/conversations", params)["id"]
    room = f"/conversations/{room_id}"
    request_id = os.environ.get("AGENTTREE_REQUEST_ID") or str(uuid4())
    print(f"Conversation {room_id}; request {request_id}", file=sys.stderr)
    call(room + "/messages", {"request_id": request_id, "text": prompt})
    for _ in range(100):
        current = call(room)
        if current["active_turn"] is None:
            if current["state"] == "DIRECT_CHAT":
                print(call(room + "/final")["message"]["text"])
            else:
                print(json.dumps({"state": current["state"], "questions": current["questions"],
                                  "requirements": current["requirements"]}, ensure_ascii=False, indent=2))
            return
        time.sleep(1)
    print(f"Work continues in {room}. Reopen the conversation without changing the request ID.")


if __name__ == "__main__":
    main()
