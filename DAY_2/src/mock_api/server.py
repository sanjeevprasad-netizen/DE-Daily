"""RetailCo mock API.

Behaviour (all configurable by env var):
  * POST /oauth/token  client-credentials -> bearer token, expires in MOCK_TOKEN_TTL seconds (900)
  * GET  /orders, /customers  ?updated_since=<iso>&page=<n>&page_size=<n>   (page-based, inclusive >=)
  * 60 requests/minute per client -> HTTP 429 + Retry-After
  * MOCK_ERROR_RATE (default 0.10) of data requests return HTTP 500
  * POST /admin/simulate  {"new_orders": 5, "update_orders": 3}   create/modify orders "now"
  * POST /admin/schema    {"channel": true}   start emitting the new `channel` field on orders
  * GET  /admin/state     counters, for demos
Seeded data includes a few deliberately malformed records so the reject path has something to show.
"""

import json
import os
import random
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CLIENT_ID = os.environ.get("API_CLIENT_ID", "retailco-analytics")
CLIENT_SECRET = os.environ.get("API_CLIENT_SECRET", "mock-secret-local-only")
TOKEN_TTL = int(os.environ.get("MOCK_TOKEN_TTL", "900"))
ERROR_RATE = float(os.environ.get("MOCK_ERROR_RATE", "0.10"))
RATE_LIMIT = int(os.environ.get("MOCK_RATE_LIMIT", "60"))

LOCK = threading.Lock()
STATE = {"orders": [], "customers": [], "channel": False, "tokens": {}, "calls": [], "stats": {"500s": 0, "429s": 0}}
RNG = random.Random(42)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def make_order(oid: int, when: datetime) -> dict:
    o = {
        "order_id": oid,
        "customer_id": RNG.randint(1, 40),
        "status": RNG.choice(["placed", "paid", "shipped", "delivered"]),
        "total_amount": f"{RNG.uniform(5, 900):.2f}",
        "currency": RNG.choice(["INR", "AED", "SAR"]),
        "created_at": iso(when),
        "updated_at": iso(when),
    }
    if STATE["channel"]:
        o["channel"] = RNG.choice(["web", "app", "store"])
    return o


def seed() -> None:
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=3)
    for i in range(1, 41):
        t = start + timedelta(minutes=i * 7)
        STATE["customers"].append({
            "customer_id": i, "name": f"Customer {i}", "email": f"c{i}@example.com",
            "city": RNG.choice(["Delhi", "Dubai", "Riyadh", "Mumbai"]),
            "created_at": iso(t), "updated_at": iso(t)})
    for i in range(1, 121):
        STATE["orders"].append(make_order(i, start + timedelta(minutes=i * 11)))
    # malformed records -> stg_api_rejects
    STATE["orders"][9]["total_amount"] = "N/A"
    STATE["orders"][49].pop("customer_id")
    STATE["orders"][89]["total_amount"] = "-15.00"
    STATE["customers"][5]["name"] = ""


def simulate(new_orders: int, update_orders: int) -> dict:
    now = datetime.now(timezone.utc)
    with LOCK:
        next_id = max(o["order_id"] for o in STATE["orders"]) + 1
        for k in range(new_orders):
            STATE["orders"].append(make_order(next_id + k, now + timedelta(milliseconds=k)))
        healthy = [o for o in STATE["orders"] if isinstance(o.get("customer_id"), int)
                   and o["total_amount"].replace(".", "", 1).isdigit()]
        for o in RNG.sample(healthy, min(update_orders, len(healthy))):
            o["status"] = RNG.choice(["paid", "shipped", "delivered", "returned"])
            o["updated_at"] = iso(now + timedelta(seconds=1))
            if STATE["channel"]:
                o["channel"] = RNG.choice(["web", "app", "store"])
    return {"new_orders": new_orders, "updated": update_orders, "total_orders": len(STATE["orders"])}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter
        if os.environ.get("MOCK_VERBOSE"):
            super().log_message(fmt, *args)

    def _send(self, code: int, body: dict, headers: dict | None = None) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_POST(self):
        path = urlparse(self.path).path
        raw = self._body()
        if path == "/oauth/token":
            form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            if (form.get("grant_type") != "client_credentials" or form.get("client_id") != CLIENT_ID
                    or form.get("client_secret") != CLIENT_SECRET):
                return self._send(401, {"error": "invalid_client"})
            token = uuid.uuid4().hex
            with LOCK:
                STATE["tokens"][token] = time.time() + TOKEN_TTL
            return self._send(200, {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_TTL})
        if path == "/admin/simulate":
            args = json.loads(raw or b"{}")
            return self._send(200, simulate(int(args.get("new_orders", 5)), int(args.get("update_orders", 3))))
        if path == "/admin/schema":
            args = json.loads(raw or b"{}")
            STATE["channel"] = bool(args.get("channel", True))
            return self._send(200, {"channel": STATE["channel"]})
        self._send(404, {"error": "not found"})

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/admin/state":
            return self._send(200, {"orders": len(STATE["orders"]), "customers": len(STATE["customers"]),
                                    "channel": STATE["channel"], **STATE["stats"]})
        if url.path not in ("/orders", "/customers"):
            return self._send(404, {"error": "not found"})

        auth = self.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip()
        with LOCK:
            expires = STATE["tokens"].get(token)
            if not expires or expires < time.time():
                return self._send(401, {"error": "invalid_or_expired_token"})
            now = time.time()
            STATE["calls"] = [t for t in STATE["calls"] if now - t < 60]
            if len(STATE["calls"]) >= RATE_LIMIT:
                STATE["stats"]["429s"] += 1
                wait = max(1, int(60 - (now - STATE["calls"][0])) + 1)
                return self._send(429, {"error": "rate_limited"}, {"Retry-After": str(wait)})
            STATE["calls"].append(now)
            if RNG.random() < ERROR_RATE:
                STATE["stats"]["500s"] += 1
                return self._send(500, {"error": "intermittent server error"})
            rows = list(STATE[url.path.strip("/")])

        since = q.get("updated_since")
        if since:
            cutoff = datetime.fromisoformat(since.replace("Z", "+00:00"))
            rows = [r for r in rows if datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00")) >= cutoff]
        rows.sort(key=lambda r: (r["updated_at"], r.get("order_id") or r.get("customer_id") or 0))
        size = max(1, min(int(q.get("page_size", 50)), 200))
        page = max(1, int(q.get("page", 1)))
        pages = max(1, -(-len(rows) // size))
        self._send(200, {"data": rows[(page - 1) * size: page * size], "page": page,
                         "page_size": size, "total_pages": pages, "total": len(rows)})


def main() -> None:
    seed()
    port = int(os.environ.get("MOCK_PORT", "8099"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"RetailCo mock API on http://127.0.0.1:{port} (token ttl {TOKEN_TTL}s, error rate {ERROR_RATE})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
