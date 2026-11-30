"""REST API connector: JSON endpoints with authentication and pagination.

Each configured endpoint path is one discoverable object. Nested objects are flattened with "_"
(same rule as JSON files); lists inside a record are kept as JSON text.

Safety rules:
- Only http(s). Link-local / cloud metadata addresses are refused.
- Redirects are not followed, and next-page URLs (cursor or Link header) must stay on the same
  scheme/host/port as the base URL, so credentials are never sent to another host.
- Response size, page count and timeouts are bounded.
"""
from __future__ import annotations

import ipaddress
import json
import socket
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
import pandas as pd

from app.connectors.base import ConfigField, Connector, ConnectorError, DataError, DiscoveredObject, ReadResult
from app.connectors.inference import coerce_dates, dataframe_to_arrow, infer

MAX_PAGE_BYTES = 25 * 1024 * 1024
DISCOVERY_PAGES = 3
RECORD_KEYS = ("data", "results", "items", "records", "rows", "value", "entries")
BLOCKED_HOSTS = {"metadata.google.internal", "metadata"}

AUTH_FIELDS = ["bearer", "api_key", "basic"]
PAGED = ["page", "offset", "cursor"]


def get_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in [p for p in path.split(".") if p]:
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


class RestApiConnector(Connector):
    type = "rest_api"
    label = "REST API"
    category = "apis"
    description = ("Ingest JSON from REST endpoints: bearer / API key / basic auth, page, offset, cursor or "
                   "Link-header pagination, nested JSON flattened, incremental by a timestamp field.")
    modes = ["full", "incremental", "scheduled"]
    capabilities = ["connection_test", "schema_discovery", "pagination", "incremental_watermark", "quarantine"]
    fields = [
        ConfigField("base_url", "Base URL", placeholder="https://api.example.com/v1",
                    help="Demo API: http://demo-rest-api:8080 from Docker, http://localhost:8089 from your PC."),
        ConfigField("endpoints", "Endpoints", type="textarea", placeholder="/api/tickets\n/api/agents",
                    help="One path per line. Each endpoint becomes an object you can ingest."),
        ConfigField("auth_type", "Authentication", type="select", required=False, default="none",
                    options=["none", "bearer", "api_key", "basic"]),
        ConfigField("auth_header", "API key header", required=False, default="X-API-Key",
                    show_if={"field": "auth_type", "values": ["api_key"]}),
        ConfigField("username", "Username", show_if={"field": "auth_type", "values": ["basic"]}),
        ConfigField("credential", "Token / API key / password", type="password", secret=True,
                    show_if={"field": "auth_type", "values": AUTH_FIELDS}),
        ConfigField("records_path", "Records path", required=False, placeholder="data",
                    help="Dot path to the list of records in the response (e.g. data or result.items). Empty = auto-detect."),
        ConfigField("pagination", "Pagination", type="select", required=False, default="none",
                    options=["none", "page", "offset", "cursor", "link_header"]),
        ConfigField("page_param", "Page parameter", required=False, default="page",
                    show_if={"field": "pagination", "values": ["page"]}),
        ConfigField("offset_param", "Offset parameter", required=False, default="offset",
                    show_if={"field": "pagination", "values": ["offset"]}),
        ConfigField("cursor_param", "Cursor parameter", required=False, default="cursor",
                    show_if={"field": "pagination", "values": ["cursor"]}),
        ConfigField("next_cursor_path", "Next cursor path", required=False, default="next_cursor",
                    help="Dot path to the next cursor (or next-page URL) in the response.",
                    show_if={"field": "pagination", "values": ["cursor"]}),
        ConfigField("page_size_param", "Page size parameter", required=False, default="limit",
                    show_if={"field": "pagination", "values": PAGED}),
        ConfigField("page_size", "Page size", type="number", required=False, default=100,
                    show_if={"field": "pagination", "values": PAGED}),
        ConfigField("incremental_param", "Incremental query parameter", required=False, placeholder="updated_since",
                    help="Optional. Sent with the last watermark on incremental runs; records are also filtered by ORBIT."),
        ConfigField("query_params", "Extra query parameters", type="textarea", required=False, placeholder="status=open",
                    help="Optional, one key=value per line, sent on every request."),
        ConfigField("max_pages", "Max pages per run", type="number", required=False, default=100),
        ConfigField("timeout_s", "Request timeout (s)", type="number", required=False, default=30),
    ]

    # ── configuration helpers ────────────────────────────────────────────
    def _endpoints(self) -> list[str]:
        return [e.strip() for e in str(self.config.get("endpoints") or "").splitlines() if e.strip()]

    def _static_params(self) -> dict[str, str]:
        out = {}
        for line in str(self.config.get("query_params") or "").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                if k.strip():
                    out[k.strip()] = v.strip()
        return out

    def _int(self, name: str, default: int) -> int:
        try:
            return int(self.value(name, default))
        except (TypeError, ValueError):
            return default

    def validate(self) -> list[dict]:
        errors = super().validate()
        url = str(self.config.get("base_url") or "")
        if url and urlsplit(url).scheme not in ("http", "https"):
            errors.append({"field": "base_url", "message": "Base URL must start with http:// or https://"})
        elif url and not urlsplit(url).hostname:
            errors.append({"field": "base_url", "message": "Base URL has no host name"})
        if self.config.get("endpoints") is not None and not self._endpoints():
            errors.append({"field": "endpoints", "message": "Add at least one endpoint path"})
        for e in self._endpoints():
            if urlsplit(e).scheme or e.startswith("//"):
                errors.append({"field": "endpoints", "message": f"'{e}' must be a path relative to the base URL"})
        for name in ("page_size", "max_pages", "timeout_s"):
            if self.config.get(name) not in (None, "") and self._int(name, 0) < 1:
                errors.append({"field": name, "message": "Must be a positive number"})
        return errors

    # ── HTTP ─────────────────────────────────────────────────────────────
    def _origin(self, url: str) -> tuple[str, str, int | None]:
        p = urlsplit(url)
        return p.scheme, (p.hostname or "").lower(), p.port or (443 if p.scheme == "https" else 80)

    def _check_host(self, url: str) -> None:
        host = urlsplit(url).hostname or ""
        if host.lower() in BLOCKED_HOSTS:
            raise ConnectorError(f"Host '{host}' is not allowed", retryable=False)
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as exc:
            raise ConnectorError(f"Cannot resolve host '{host}' — check the base URL.", retryable=True) from exc
        for info in infos:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
                raise ConnectorError(f"Host '{host}' resolves to a link-local/metadata address ({ip}), which is not allowed.", retryable=False)

    def _client(self) -> httpx.Client:
        headers = {"Accept": "application/json", "User-Agent": "ORBIT-AI/1.0"}
        auth = None
        kind = self.value("auth_type", "none")
        cred = self.secrets.get("credential") or ""
        if kind == "bearer":
            headers["Authorization"] = f"Bearer {cred}"
        elif kind == "api_key":
            headers[str(self.value("auth_header", "X-API-Key"))] = cred
        elif kind == "basic":
            auth = httpx.BasicAuth(str(self.config.get("username") or ""), cred)
        return httpx.Client(headers=headers, auth=auth, timeout=self._int("timeout_s", 30), follow_redirects=False)

    def _url(self, endpoint: str) -> str:
        return urljoin(str(self.config["base_url"]).rstrip("/") + "/", endpoint.lstrip("/"))

    def _get(self, client: httpx.Client, url: str, params: dict | None) -> Any:
        for attempt in range(3):
            try:
                r = client.get(url, params=params)
            except httpx.TimeoutException as exc:
                if attempt < 2:
                    continue
                raise ConnectorError(f"Request to {url} timed out after {self._int('timeout_s', 30)}s", retryable=True) from exc
            except httpx.TransportError as exc:
                raise ConnectorError(f"Cannot reach {urlsplit(url).netloc}: {exc}", retryable=True) from exc
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < 2:
                    try:
                        wait = float(r.headers.get("Retry-After", 2 ** attempt))
                    except ValueError:
                        wait = 2 ** attempt
                    time.sleep(min(max(wait, 0.5), 10))
                    continue
                raise ConnectorError(f"HTTP {r.status_code} from {url} after 3 attempts", retryable=True)
            if r.status_code in (401, 403):
                raise ConnectorError(f"HTTP {r.status_code}: the API rejected the credentials — check authentication settings.", retryable=False)
            if 300 <= r.status_code < 400:
                raise ConnectorError(f"HTTP {r.status_code} redirect to {r.headers.get('location')} — use the final URL as base URL.", retryable=False)
            if r.status_code >= 400:
                raise ConnectorError(f"HTTP {r.status_code} from {url}: {r.text[:200]}", retryable=False)
            if len(r.content) > MAX_PAGE_BYTES:
                raise DataError(f"Response from {url} is larger than {MAX_PAGE_BYTES // (1024 * 1024)} MB")
            try:
                return r, r.json()
            except ValueError as exc:
                raise DataError(f"Response from {url} is not JSON (content-type: {r.headers.get('content-type', '?')})") from exc
        raise ConnectorError(f"Request to {url} failed", retryable=True)  # pragma: no cover

    def _records(self, payload: Any) -> list:
        path = str(self.config.get("records_path") or "").strip()
        if path and isinstance(payload, list):
            return payload  # endpoints of the same API may return a bare array; no path needed then
        if path:
            found = get_path(payload, path)
            if not isinstance(found, list):
                raise DataError(f"Records path '{path}' does not point to a list in the response")
            return found
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for k in RECORD_KEYS:
                if isinstance(payload.get(k), list):
                    return payload[k]
            lists = [v for v in payload.values() if isinstance(v, list)]
            if len(lists) == 1:
                return lists[0]
            return [payload]  # a single object response is one record
        raise DataError("The response is not a JSON object or array")

    def _same_origin(self, next_url: str) -> str:
        absolute = urljoin(str(self.config["base_url"]), next_url)
        if self._origin(absolute) != self._origin(str(self.config["base_url"])):
            raise ConnectorError(f"Next-page URL {absolute} points to another host; refusing to send credentials there.", retryable=False)
        return absolute

    def _pages(self, endpoint: str, *, max_pages: int, extra: dict | None = None) -> Iterator[tuple[list, bool]]:
        """Yield (records, more_pages_possible) for each page."""
        url = self._url(endpoint)
        self._check_host(url)
        mode = self.value("pagination", "none")
        size = self._int("page_size", 100)
        params: dict[str, Any] = {**self._static_params(), **(extra or {})}
        page, offset = 1, 0
        if mode in PAGED:
            params[str(self.value("page_size_param", "limit"))] = size
        with self._client() as client:
            for n in range(max_pages):
                req = dict(params)
                if mode == "page":
                    req[str(self.value("page_param", "page"))] = page
                elif mode == "offset":
                    req[str(self.value("offset_param", "offset"))] = offset
                r, payload = self._get(client, url, req)
                records = self._records(payload)
                if mode == "none":
                    yield records, False
                    return
                if mode == "page":
                    more = len(records) >= size
                    page += 1
                elif mode == "offset":
                    more = len(records) >= size
                    offset += len(records)
                elif mode == "cursor":
                    nxt = get_path(payload, str(self.value("next_cursor_path", "next_cursor")))
                    more = bool(nxt) and bool(records)
                    if more:
                        if isinstance(nxt, str) and (nxt.startswith("http://") or nxt.startswith("https://") or nxt.startswith("/")):
                            url, params = self._same_origin(nxt), {}
                        else:
                            params[str(self.value("cursor_param", "cursor"))] = nxt
                else:  # link_header
                    nxt = r.links.get("next", {}).get("url")
                    more = bool(nxt) and bool(records)
                    if more:
                        url, params = self._same_origin(nxt), {}
                yield records, more and n + 1 >= max_pages
                if not more:
                    return

    def _fetch(self, endpoint: str, *, max_pages: int, extra: dict | None = None) -> tuple[list[dict], list[dict], bool]:
        records, bad, truncated = [], [], False
        for page_records, cut in self._pages(endpoint, max_pages=max_pages, extra=extra):
            for rec in page_records:
                if isinstance(rec, dict):
                    records.append(rec)
                else:
                    bad.append({"row": {"raw": json.dumps(rec, default=str)[:500]}, "reason": f"record {len(records) + len(bad) + 1} is not a JSON object"})
            truncated = truncated or cut
        return records, bad, truncated

    @staticmethod
    def _frame(records: list[dict]) -> pd.DataFrame:
        df = pd.json_normalize(records, sep="_")
        for col in df.columns:
            if df[col].dtype == object and df[col].map(lambda v: isinstance(v, (list, dict))).any():
                df[col] = df[col].map(lambda v: json.dumps(v, default=str) if isinstance(v, (list, dict)) else v)
        coerce_dates(df)
        return df

    def _check_endpoint(self, object_name: str) -> None:
        if object_name not in self._endpoints():
            raise DataError(f"Endpoint '{object_name}' is not configured on this source")

    # ── Connector interface ──────────────────────────────────────────────
    def test(self) -> str:
        endpoints = self._endpoints()
        if not endpoints:
            raise ConnectorError("No endpoints configured", retryable=False)
        records, bad, _ = self._fetch(endpoints[0], max_pages=1)
        note = f" ({len(bad)} non-object item(s) will be quarantined)" if bad else ""
        return (f"HTTP 200 from {endpoints[0]} · {len(records)} record(s) on the first page{note} · "
                f"pagination: {self.value('pagination', 'none')} · auth: {self.value('auth_type', 'none')}")

    def discover(self, sample_size: int = 50) -> list[DiscoveredObject]:
        out, failures = [], []
        for ep in self._endpoints():
            try:
                records, bad, _ = self._fetch(ep, max_pages=DISCOVERY_PAGES)
            except ConnectorError as exc:  # one broken endpoint must not hide the others
                failures.append(f"{ep}: {exc}")
                out.append(DiscoveredObject(name=ep, object_type="endpoint", schema=[], warnings=[f"Discovery failed: {exc}"]))
                continue
            if not records:
                out.append(DiscoveredObject(name=ep, object_type="endpoint", schema=[], warnings=[
                    "The endpoint returned no records, so no schema could be inferred."]))
                continue
            warnings = [f"Schema inferred from {len(records)} record(s) on the first page(s); fields that only appear later are added on ingestion."]
            if bad:
                warnings.append(f"{len(bad)} item(s) are not JSON objects — they will be quarantined on ingestion.")
            meta = infer(dataframe_to_arrow(self._frame(records)), sample_size, warnings)
            meta["row_estimate"] = None  # unknown until every page has been read
            out.append(DiscoveredObject(name=ep, object_type="endpoint", **meta))
        if failures and len(failures) == len(out):
            raise DataError("; ".join(failures))
        return out

    def read(self, object_name: str, *, watermark_column: str | None = None, watermark_value: str | None = None,
             limit: int | None = None) -> ReadResult:
        self._check_endpoint(object_name)
        extra = {}
        inc_param = str(self.config.get("incremental_param") or "").strip()
        if watermark_column and watermark_value and inc_param:
            extra[inc_param] = watermark_value
        max_pages = self._int("max_pages", 100)
        records, bad, truncated = self._fetch(object_name, max_pages=max_pages, extra=extra)
        notes = [f"Fetched {len(records):,} record(s) from {object_name}"]
        if truncated:
            notes.append(f"Stopped after {max_pages} page(s) (Max pages per run); more data may be available.")
        if not records:
            return ReadResult(table=dataframe_to_arrow(pd.DataFrame()), quarantined=bad, notes=notes)
        df = self._frame(records)
        wm_max = None
        if watermark_column:
            if watermark_column not in df.columns:
                raise DataError(f"Watermark field '{watermark_column}' is missing from the API response")
            df, wm_max, dropped = self._filter_watermark(df, watermark_column, watermark_value)
            if dropped:
                notes.append(f"{dropped:,} record(s) at or before the watermark were skipped")
        if limit:
            df = df.head(limit)
        return ReadResult(table=dataframe_to_arrow(df), quarantined=bad, watermark_max=wm_max, notes=notes)

    @staticmethod
    def _filter_watermark(df: pd.DataFrame, col: str, value: str | None) -> tuple[pd.DataFrame, str | None, int]:
        s = df[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            tz = getattr(s.dt, "tz", None)
            if value is not None:
                bound = pd.Timestamp(value)
                if tz is not None and bound.tzinfo is None:
                    bound = bound.tz_localize("UTC")
                elif tz is None and bound.tzinfo is not None:
                    bound = bound.tz_convert("UTC").tz_localize(None)
                keep = s > bound
            else:
                keep = s.notna()
            out = df[keep]
            mx = out[col].max() if len(out) else None
            return out, (mx.isoformat() if mx is not None and not pd.isna(mx) else None), int((~keep).sum())
        if pd.api.types.is_numeric_dtype(s):
            keep = s > float(value) if value is not None else s.notna()
            out = df[keep]
            mx = out[col].max() if len(out) else None
            text = None if mx is None or pd.isna(mx) else (str(int(mx)) if float(mx).is_integer() else str(mx))
            return out, text, int((~keep).sum())
        as_text = s.astype("string")
        keep = (as_text > value) if value is not None else as_text.notna()
        keep = keep.fillna(False).astype(bool)
        out = df[keep]
        mx = as_text[keep].max() if keep.any() else None
        return out, (str(mx) if mx is not None else None), int((~keep).sum())
