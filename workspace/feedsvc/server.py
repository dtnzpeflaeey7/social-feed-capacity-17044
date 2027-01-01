"""HTTP adapter (stdlib http.server) and live-stack entrypoint.

In the Compose stack the API container talks to PostgreSQL and Redis over
the isolated internal network and exposes port 8080 only inside that
network.  Offline, the same handler runs against the in-memory store so the
verifier can exercise real HTTP behaviour without containers.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from feedsvc.config import Settings
from feedsvc.db import MemoryStore, PostgresStore
from feedsvc.errors import FeedError, ValidationError
from feedsvc.redis_client import MemoryCache, RedisCache
from feedsvc.service import FeedService


def build_service(config: Settings | None = None) -> FeedService:
    config = (config or Settings.from_env()).validate()
    if config.database_url:
        store = PostgresStore(config.database_url)
        store.init_schema()
    else:
        store = MemoryStore()
    cache = RedisCache(config.redis_url) if config.redis_url else MemoryCache()
    service = FeedService(store, cache, config)
    if store.count_posts() == 0:
        service.seed()
    return service


def _int_param(params: dict, name: str, default=None):
    values = params.get(name)
    if not values:
        return default
    try:
        return int(values[0])
    except ValueError:
        raise ValidationError(f"parameter {name} must be an integer")


class FeedHandler(BaseHTTPRequestHandler):
    service: FeedService = None  # set by make_server
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep container logs readable
        return

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if status == 429 and "retry_after" in payload:
            self.send_header("Retry-After", str(payload["retry_after"]))
        self.end_headers()
        self.wfile.write(body)

    def _client_id(self) -> str:
        return self.headers.get("X-Client-Id") or self.client_address[0]

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValidationError("request body must be JSON")
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        return data

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        svc = self.service
        try:
            if parsed.path == "/health":
                self._send(200, svc.health())
            elif parsed.path == "/feed":
                viewer = _int_param(params, "viewer", 1)
                limit = _int_param(params, "limit", None)
                cursor = params.get("cursor", [None])[0]
                page = svc.get_feed(viewer, limit=limit, cursor=cursor,
                                    client_id=self._client_id())
                self._send(200, page.to_dict())
            elif parsed.path == "/post":
                viewer = _int_param(params, "viewer", 1)
                post_id = _int_param(params, "id", None)
                if post_id is None:
                    raise ValidationError("id is required")
                self._send(200, svc.get_post(viewer, post_id,
                                             client_id=self._client_id()))
            elif parsed.path == "/leaderboard":
                limit = _int_param(params, "limit", None)
                self._send(200, {"entries": svc.leaderboard(
                    limit=limit, client_id=self._client_id())})
            elif parsed.path == "/metrics":
                self._send(200, svc.metrics())
            elif parsed.path == "/capacity":
                rps = float(params.get("rps", ["1000"])[0])
                p95 = float(params.get("p95_ms", ["120"])[0])
                self._send(200, svc.capacity(requests_per_sec=rps,
                                             p95_ms=p95))
            else:
                self._send(404, {"error": "not_found",
                                 "message": f"no route {parsed.path}"})
        except FeedError as exc:
            self._send(exc.status, exc.to_dict())
        except Exception as exc:  # surface as 500 JSON, never hang
            self._send(500, {"error": "internal", "message": str(exc)})

    def do_POST(self):
        parsed = urlparse(self.path)
        svc = self.service
        try:
            data = self._body()
            if parsed.path == "/posts":
                result = svc.create_post(
                    int(data["author_id"]), str(data.get("text", "")),
                    str(data.get("visibility", "public")))
                self._send(201, result)
            elif parsed.path == "/edit":
                self._send(200, svc.edit_post(int(data["author_id"]),
                                              int(data["post_id"]),
                                              str(data.get("text", ""))))
            elif parsed.path == "/delete":
                self._send(200, svc.delete_post(int(data["author_id"]),
                                                int(data["post_id"])))
            elif parsed.path == "/like":
                self._send(200, svc.like_post(int(data["user_id"]),
                                              int(data["post_id"]),
                                              data.get("event_id")))
            elif parsed.path == "/unlike":
                self._send(200, svc.unlike_post(int(data["user_id"]),
                                                int(data["post_id"]),
                                                data.get("event_id")))
            elif parsed.path == "/comment":
                self._send(201, svc.comment_post(
                    int(data["user_id"]), int(data["post_id"]),
                    str(data.get("text", "")), data.get("event_id")))
            elif parsed.path == "/block":
                self._send(200, svc.block_user(int(data["user_id"]),
                                               int(data["blocked_id"])))
            elif parsed.path == "/mute":
                self._send(200, svc.mute_user(int(data["user_id"]),
                                              int(data["muted_id"])))
            elif parsed.path == "/follow":
                self._send(200, svc.follow_user(int(data["user_id"]),
                                                int(data["followee_id"])))
            elif parsed.path == "/admin/flush":
                self._send(200, svc.flush_counters(data.get("flush_id")))
            elif parsed.path == "/admin/seed":
                self._send(200, svc.seed(
                    n_users=data.get("users"), n_posts=data.get("posts"),
                    seed_value=data.get("seed")))
            elif parsed.path == "/admin/load":
                self._send(200, svc.run_load(
                    total=int(data.get("total", 200)),
                    concurrency=int(data.get("concurrency", 8)),
                    viewer_id=int(data.get("viewer", 1)),
                    hot_post_id=int(data.get("hot_post_id", 1))))
            else:
                self._send(404, {"error": "not_found",
                                 "message": f"no route {parsed.path}"})
        except FeedError as exc:
            self._send(exc.status, exc.to_dict())
        except (KeyError, TypeError, ValueError) as exc:
            self._send(400, {"error": "validation_error",
                             "message": f"missing or invalid field: {exc}"})
        except Exception as exc:
            self._send(500, {"error": "internal", "message": str(exc)})


def make_server(service: FeedService, host: str, port: int):
    handler = type("BoundFeedHandler", (FeedHandler,),
                   {"service": service})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    config = Settings.from_env().validate()
    service = build_service(config)
    server = make_server(service, config.host, config.port)
    print(f"feedsvc listening on {config.host}:{config.port} "
          f"store={service.store.kind} cache={service.cache.kind}",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
