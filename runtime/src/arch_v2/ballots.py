"""Compact ballots and a shared, crash-conservative budget for one eight-slot batch."""

from __future__ import annotations

import json
import os
import time
from threading import Lock

from .assets import read, save
from .campaign_state import now, stamp

RESERVE = 16384


OUTPUT = 8192


FIRST_LINE = 'Return ONLY compact JSON {"action_ids":[...]} in preference order with no rationale or extra keys.'


TRANSIENT = {429, 500, 502, 503, 504}


COUNTERS = ("calls", "tokens", "token_upper", "unknown_usage")


def ballot_schema(ids, rank):
    if not 1 <= rank <= len(ids) or len(ids) != len(set(ids)):
        raise ValueError("Invalid menu or ballot length")
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["action_ids"],
        "properties": {
            "action_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": rank,
                "items": {"type": "string", "enum": list(ids)},
            }
        },
    }


def parse_ballot(value, ids, rank):
    if not isinstance(value, dict) or set(value) != {"action_ids"}:
        raise ValueError("Unexpected ballot shape")
    result = value["action_ids"]
    if (
        not isinstance(result, list)
        or not 1 <= len(result) <= rank
        or any(not isinstance(x, str) or x not in ids for x in result)
        or len(set(result)) != len(result)
    ):
        raise ValueError("Invalid ballot choices")
    return result


def request_payload(config, prompt, schema):
    fmt = {
        "type": "json_schema",
        "name": "crystal_edits",
        "strict": True,
        "schema": schema,
    }
    effort = config["default_reasoning_effort"]
    body = dict(
        model=config["default_model"],
        input=prompt,
        text={"format": fmt},
        store=False,
        max_output_tokens=OUTPUT,
    )
    if effort:
        body["reasoning"] = {"effort": effort}
    if (
        len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
        + OUTPUT
        + 64
        > RESERVE
    ):
        raise ValueError("Menu exceeds the reservation bound")
    return body


def prepare_ballot(folder, prompt, catalog, rank, config):
    folder.mkdir(parents=True, exist_ok=True)
    ids = [a["action_id"] for a, _ in catalog]
    schema = ballot_schema(ids, rank)
    body = request_payload(config, prompt, schema)
    identity = dict(
        prompt_sha256=stamp(prompt),
        payload_sha256=stamp(body),
        available=ids,
        requested=rank,
    )
    if (folder / "intent.json").exists() and read(folder / "intent.json") != identity:
        raise ValueError("Pending ballot no longer matches its inputs")
    save(folder / "intent.json", identity)
    save(folder / "visible_menu.json", [a for a, _ in catalog])
    (folder / "prompt.txt").write_text(prompt, encoding="utf8")
    return body, ids


def records(folder):
    rows = []
    for path in sorted(folder.glob("post_*/post_reserved.json")):
        done = path.with_name("post_finished.json")
        rows.append(
            read(done)
            if done.exists()
            else dict(
                calls=1,
                tokens=0,
                token_upper=RESERVE,
                unknown_usage=1,
                status="interrupted",
                retryable=False,
                ids=[],
            )
        )
    return rows


class Budget:
    def __init__(self, state, limits, batch):
        self.lock = Lock()
        self.limits = limits
        self.calls, self.upper = state["calls"], state["token_upper"]
        self.retries = state.get("transport_retries", 0)
        for folder in batch.glob("decision_*"):
            prior = records(folder)
            self.calls += sum(r["calls"] for r in prior)
            self.upper += sum(r["token_upper"] for r in prior)
            self.retries += max(0, len(prior) - 1)

    def reserve(self, receipt, retry):
        with self.lock:
            if (
                self.calls >= self.limits.calls
                or self.upper + RESERVE > self.limits.tokens
                or (retry and self.retries >= 15)
            ):
                return False
            receipt.parent.mkdir(exist_ok=True)
            save(receipt, dict(utc=now(), time=time.time(), token_reserve=RESERVE))
            self.calls += 1
            self.upper += RESERVE
            self.retries += int(retry)
            return True

    def finish(self, receipt, row):
        with self.lock:
            save(receipt, row)
            self.upper += row["token_upper"] - RESERVE
            if self.upper > self.limits.tokens:
                raise ValueError("Service token usage exceeded the bound")


def send_ballot(body, ids, rank, folder, config, key, budget):
    import re

    import requests

    if (folder / "choice.json").exists():
        return read(folder / "choice.json")
    prior = records(folder)
    endpoint = config["api_base_url"].rstrip("/") + "/responses"
    proxy = os.environ.get("CRYSTAL_HTTPS_PROXY")
    if proxy is None:
        proxy = resolve_api_proxy(endpoint)
    with requests.Session() as session:
        session.trust_env = False
        if proxy:
            session.proxies["https"] = proxy
        while len(prior) < 4 and (not prior or prior[-1].get("retryable")):
            i = len(prior)
            attempt = folder / f"post_{i:02d}"
            if not budget.reserve(attempt / "post_reserved.json", bool(i)):
                break
            if i:
                time.sleep((5, 15, 30)[i - 1])
            started = time.time()
            row = dict(
                calls=1,
                tokens=0,
                token_upper=RESERVE,
                unknown_usage=1,
                ids=[],
                status="invalid_response",
                retryable=False,
                truncated=False,
                started=started,
            )
            try:
                reply = session.post(
                    endpoint,
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                    timeout=config["request_timeout_seconds"],
                    allow_redirects=False,
                )
                row["http_status"] = reply.status_code
                if reply.status_code != 200:
                    row.update(
                        status="http_error",
                        retryable=reply.status_code in TRANSIENT,
                        fatal=reply.status_code not in TRANSIENT,
                    )
                else:
                    result = reply.json()
                    usage = normalized_usage(result.get("usage"))
                    row.update(
                        tokens=usage["total_tokens"],
                        token_upper=usage["total_tokens"],
                        unknown_usage=0,
                    )
                    returned = result.get("model", "")
                    requested = config["default_model"]
                    if returned != requested and not (
                        config["api_provider_mode"] != "json_mode"
                        and re.fullmatch(
                            re.escape(requested) + r"-\d{4}-\d{2}-\d{2}", returned
                        )
                    ):
                        row.update(fatal=True)
                        raise ValueError("Unexpected model identity")
                    if result.get("status") == "completed":
                        message = "".join(
                            part["text"]
                            for item in result.get("output", [])
                            if item.get("type") == "message"
                            for part in item.get("content", [])
                            if part.get("type") == "output_text"
                        )
                        selected = parse_ballot(json.loads(message), ids, rank)
                        row.update(ids=selected, status="valid")
                    else:
                        reason = (result.get("incomplete_details") or {}).get("reason")
                        row.update(
                            status="incomplete", truncated=reason == "max_output_tokens"
                        )
            except requests.RequestException as exc:
                row.update(
                    status="transport_error",
                    retryable=True,
                    error_type=type(exc).__name__,
                )
            except (ValueError, TypeError, KeyError) as exc:
                row["error_type"] = type(exc).__name__
            row["finished"] = time.time()
            budget.finish(attempt / "post_finished.json", row)
            prior.append(row)
    last = prior[-1] if prior else {}
    answer = dict(
        ids=last.get("ids", []),
        status=last.get("status", "budget_unavailable"),
        fatal=bool(last.get("fatal")),
        retries=max(0, len(prior) - 1),
        truncated=any(r.get("truncated") for r in prior),
        **{k: sum(r[k] for r in prior) for k in COUNTERS},
    )
    save(folder / "choice.json", answer)
    return answer


def normalized_usage(value: dict | None) -> dict:
    """Token components: cached input and reasoning output are subsets, not extra cost."""
    if not isinstance(value, dict):
        raise ValueError("Missing API usage; cost unresolved, do not retry")
    inp, out = "input_tokens", "output_tokens"
    i, o, total = value.get(inp), value.get(out), value.get("total_tokens")
    if any(type(v) is not int or v < 0 for v in (i, o, total)) or i + o != total:
        raise ValueError("Incomplete or inconsistent API usage; cost unresolved")
    cached = (value.get(inp + "_details") or {}).get("cached_tokens")
    reasoning = (value.get(out + "_details") or {}).get("reasoning_tokens")
    for component, upper in ((cached, i), (reasoning, o)):
        if component is not None and (
            type(component) is not int or not 0 <= component <= upper
        ):
            raise ValueError("Invalid API usage component")
    return {
        "input_tokens": i,
        "output_tokens": o,
        "total_tokens": total,
        "cached_input_tokens": cached,
        "reasoning_tokens": reasoning,
    }


def resolve_api_proxy(endpoint: str) -> str:
    """选择系统或环境配置的代理，并遵循该目标的代理例外。"""
    from requests.utils import get_environ_proxies, select_proxy

    proxy = select_proxy(endpoint, get_environ_proxies(endpoint)) or ""
    return "http://" + proxy if proxy and "://" not in proxy else proxy
