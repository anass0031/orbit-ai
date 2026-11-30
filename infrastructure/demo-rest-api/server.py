"""Demo REST API used by the ORBIT REST connector (standard library only).

Plays the role of a SaaS support desk. Data is deterministic and relative to today, and ties into the
`shop` demo database: customer_id matches shop.customers, and the churned Enterprise customers in
Europe opened more high-priority tickets in the weeks before they left.

Endpoints (all JSON; bearer token required when DEMO_REST_TOKEN is set):
  GET /health                                   no auth
  GET /api/tickets?page=1&limit=100&updated_since=ISO   page pagination   → {"data": [...], "meta": {...}}
  GET /api/agents                               no pagination, nested objects → [...]
  GET /api/events?limit=100&cursor=...          cursor pagination           → {"items": [...], "next_cursor": ...}

Run:  python server.py            (PORT, default 8080)
"""
from __future__ import annotations

import datetime as dt
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOKEN = os.environ.get("DEMO_REST_TOKEN", "")
MAX_LIMIT = 500

PRIORITIES = ["low", "normal", "high", "urgent"]
CATEGORIES = ["billing", "bug", "how-to", "performance", "outage", "account"]
CHANNELS = ["email", "chat", "phone", "portal"]
CHURNED = {80, 160, 240, 320, 400}  # Enterprise / Europe customers churned in shop.customers


def _build_agents() -> list[dict]:
    teams = [("Tier 1", "Europe"), ("Tier 1", "North America"), ("Tier 2", "Europe"), ("Tier 2", "APAC"), ("Escalations", "Global")]
    out = []
    for i in range(1, 13):
        team, region = teams[i % len(teams)]
        out.append({"agent_id": i, "name": f"Agent {i:02d}", "email": f"agent{i:02d}@support.example",
                    "active": i % 7 != 0, "team": {"name": team, "region": region},
                    "skills": CATEGORIES[i % 3: i % 3 + 2]})
    return out


def _build_tickets(today: dt.date) -> list[dict]:
    start = dt.datetime.combine(today, dt.time(8, 0)) - dt.timedelta(days=120)
    out = []
    for n in range(1, 1201):
        customer = 1 + (n * 7) % 400
        created = start + dt.timedelta(hours=(n * 29) % (116 * 24))  # ends 4 days ago, so updated_at <= today
        # churned customers: more urgent tickets in the 6 weeks before last month
        boost = customer in CHURNED or (n % 23 == 0)
        priority = "urgent" if boost and n % 2 == 0 else PRIORITIES[(n * 3) % 4]
        status = "open" if (dt.datetime.combine(today, dt.time()) - created).days < 5 and n % 3 else ("solved" if n % 11 else "closed")
        updated = created + dt.timedelta(hours=1 + (n * 13) % 96)
        out.append({
            "ticket_id": n, "customer_id": customer, "subject": f"{CATEGORIES[n % 6].title()} issue #{n}",
            "category": CATEGORIES[n % 6], "priority": priority, "status": status, "channel": CHANNELS[n % 4],
            "agent_id": 1 + n % 12, "satisfaction": None if status == "open" else (1 + (n * 5) % 5 if not boost else 1 + n % 2),
            "created_at": created.isoformat(timespec="seconds"), "updated_at": updated.isoformat(timespec="seconds"),
            "requester": {"email": f"contact{customer}@company{customer}.com", "language": ["en", "fr", "de", "es"][customer % 4]},
        })
    return out


TICKETS: list[dict] = _build_tickets(dt.date.today())
AGENTS: list[dict] = _build_agents()
EVENTS: list[dict] = [
    {"event_id": f"evt_{i:05d}", "type": ["ticket.created", "ticket.solved", "ticket.reopened"][i % 3],
     "ticket_id": 1 + (i * 3) % 1200, "occurred_at": TICKETS[(i * 3) % 1200]["updated_at"]}
    for i in range(1, 451)
]


def _int(q: dict, key: str, default: int) -> int:
    try:
        return max(1, int(q.get(key, [default])[0]))
    except ValueError:
        return default


class Handler(BaseHTTPRequestHandler):
    server_version = "OrbitDemoAPI/1.0"
    token = TOKEN

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, status: int, body) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        q = parse_qs(url.query)
        if url.path == "/health":
            return self._send(200, {"status": "ok"})
        if self.token and self.headers.get("Authorization") != f"Bearer {self.token}":
            return self._send(401, {"error": "missing or invalid bearer token"})
        limit = min(_int(q, "limit", 100), MAX_LIMIT)

        if url.path == "/api/tickets":
            rows = TICKETS
            since = q.get("updated_since", [None])[0]
            if since:
                rows = [t for t in rows if t["updated_at"] > since]
            page = _int(q, "page", 1)
            chunk = rows[(page - 1) * limit: page * limit]
            return self._send(200, {"data": chunk, "meta": {"page": page, "limit": limit, "total": len(rows),
                                                            "total_pages": (len(rows) + limit - 1) // limit}})
        if url.path == "/api/agents":
            return self._send(200, AGENTS)
        if url.path == "/api/events":
            start = int(q.get("cursor", ["0"])[0] or 0)
            chunk = EVENTS[start: start + limit]
            nxt = start + limit if start + limit < len(EVENTS) else None
            return self._send(200, {"items": chunk, "next_cursor": str(nxt) if nxt is not None else None})
        return self._send(404, {"error": f"unknown path {url.path}"})


def make_server(port: int = 0, token: str | None = None, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"token": TOKEN if token is None else token})
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"Demo REST API on :{port} (auth {'on' if TOKEN else 'off'})", flush=True)
    make_server(port).serve_forever()
