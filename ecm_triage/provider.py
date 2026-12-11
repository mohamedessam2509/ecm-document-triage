"""Client for OpenAI-compatible chat and responses endpoints.

xAI Grok is the documented default: ``POST /v1/responses`` with ``text.format``
set to a ``json_schema`` (https://docs.x.ai/docs/api-reference, checked
2026-12-11). Any endpoint that speaks the OpenAI chat-completions or responses
shape can be used instead by setting ``ECM_TRIAGE_BASE_URL``, ``ECM_TRIAGE_MODEL``
and ``ECM_TRIAGE_API_KEY_ENV``.

Structured output is a request, not a guarantee. When a provider rejects the
JSON schema, the same call is retried with a looser request shape and whatever
comes back is validated locally, so a provider without schema support still has
to produce JSON that matches the contract.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from .errors import ProviderError

RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}
API_STYLES = ("responses", "chat_completions")
STRUCTURED_OUTPUT_MODES = ("json_schema", "json_object", "none")

# A rejection that means "I do not do structured output", not "your request is wrong".
_SCHEMA_REJECTION = re.compile(r"response_format|json_schema|structured|schema", re.IGNORECASE)
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


class ProviderClient:
    """One classification call against an OpenAI-compatible endpoint."""

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        api_key_env: str = "XAI_API_KEY",
        api_style: str = "responses",
        structured_output: str = "json_schema",
        timeout: float = 120.0,
        retries: int = 2,
        backoff_seconds: float = 2.0,
        api_key: str | None = None,
    ):
        if api_style not in API_STYLES:
            raise ProviderError(
                f"api_style must be one of {', '.join(API_STYLES)}, got {api_style!r}"
            )
        if structured_output not in STRUCTURED_OUTPUT_MODES:
            raise ProviderError(
                "structured_output must be one of "
                f"{', '.join(STRUCTURED_OUTPUT_MODES)}, got {structured_output!r}"
            )
        self.api_key_env = api_key_env
        self.api_key = api_key if api_key is not None else os.environ.get(api_key_env, "")
        if not self.api_key:
            raise ProviderError(
                f"{api_key_env} is not set; run with --demo or export {api_key_env} to call the API"
            )
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_style = api_style
        self.structured_output = structured_output
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff_seconds = backoff_seconds
        self.degraded = False
        self.warnings: list[str] = []

    @classmethod
    def from_settings(cls, settings, *, api_key: str | None = None) -> "ProviderClient":
        """Build a client from the loaded :class:`~ecm_triage.config.Settings`."""
        return cls(
            model=settings.model,
            base_url=settings.base_url,
            api_key_env=settings.api_key_env,
            api_style=settings.api_style,
            structured_output=settings.structured_output,
            timeout=settings.timeout_seconds,
            api_key=api_key,
        )

    # -- public ---------------------------------------------------------
    def classify(self, *, system_prompt: str, user_prompt: str, schema: dict, schema_name: str):
        """Return ``(payload, usage)`` for one structured classification call."""
        rejection: ProviderError | None = None
        for position, mode in enumerate(_candidate_modes(self.structured_output)):
            request_body = self._request_body(
                system_prompt, user_prompt, schema, schema_name, mode
            )
            try:
                body = self._post(request_body)
            except ProviderError as exc:
                if mode != "none" and _is_schema_rejection(exc):
                    rejection = exc
                    continue
                raise
            if position and not self.degraded:
                self.degraded = True
                self.structured_output = mode
                self.warnings.append(
                    "the provider rejected JSON-schema output; the request was retried with "
                    f"structured_output={mode!r} and the JSON that came back was validated locally"
                )
            return _payload_from(body), _usage_from(body)
        raise rejection or ProviderError("the provider rejected every request shape")

    # -- request shapes -------------------------------------------------
    def _request_body(
        self, system_prompt: str, user_prompt: str, schema: dict, schema_name: str, mode: str
    ) -> dict:
        if self.api_style == "chat_completions":
            body: dict = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if mode == "json_schema":
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "schema": schema, "strict": True},
                }
            elif mode == "json_object":
                body["response_format"] = {"type": "json_object"}
            return body

        body = {
            "model": self.model,
            "input": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if mode == "json_schema":
            body["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": schema,
                    "strict": True,
                }
            }
        elif mode == "json_object":
            body["text"] = {"format": {"type": "json_object"}}
        return body

    @property
    def endpoint(self) -> str:
        path = "/chat/completions" if self.api_style == "chat_completions" else "/responses"
        return f"{self.base_url}{path}"

    # -- transport ------------------------------------------------------
    def _post(self, payload: dict) -> dict:
        url = self.endpoint
        data = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last_error: ProviderError | None = None
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = _read_error(exc)
                if exc.code in (400, 404, 422, 501) and _SCHEMA_REJECTION.search(detail):
                    raise ProviderError(
                        f"the provider rejected structured output (HTTP {exc.code}): {detail}",
                        status=exc.code,
                        retryable=False,
                    ) from exc
                retryable = exc.code in RETRYABLE_STATUS
                last_error = ProviderError(
                    f"the provider returned HTTP {exc.code}: {detail}",
                    status=exc.code,
                    retryable=retryable,
                )
                if not retryable or attempt == self.retries:
                    raise last_error from exc
                time.sleep(self._delay(exc, attempt))
            except urllib.error.URLError as exc:
                last_error = ProviderError(
                    f"could not reach {url}: {exc.reason}", retryable=True
                )
                if attempt == self.retries:
                    raise last_error from exc
                time.sleep(self.backoff_seconds * (attempt + 1))
            except json.JSONDecodeError as exc:
                raise ProviderError(f"the provider returned a non-JSON body: {exc}") from exc
        raise last_error or ProviderError("request to the provider failed")

    def _delay(self, exc: urllib.error.HTTPError, attempt: int) -> float:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if retry_after:
            try:
                return min(float(retry_after), 30.0)
            except ValueError:
                pass
        return self.backoff_seconds * (2**attempt)


def _is_schema_rejection(exc: ProviderError) -> bool:
    return exc.status in (400, 404, 422, 501) and bool(_SCHEMA_REJECTION.search(str(exc)))


def _candidate_modes(configured: str) -> list[str]:
    """Request shapes to try, starting from the configured one and loosening."""
    order = ["json_schema", "json_object", "none"]
    return order[order.index(configured):]


def _read_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - error bodies are best effort
        return exc.reason or "no body"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:500]
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)[:500]
    return str(parsed)[:500]


def _usage_from(body: dict) -> dict:
    usage = body.get("usage") if isinstance(body, dict) else None
    return usage if isinstance(usage, dict) else {}


def _payload_from(body: dict) -> dict:
    return _load_json(_output_text(body))


def _output_text(body: dict) -> str:
    """Pull the model's text out of a responses or chat-completions body."""
    if not isinstance(body, dict):
        raise ProviderError("unexpected response body from the provider")
    if body.get("error"):
        raise ProviderError(f"the provider returned an error: {body['error']}")

    chunks: list[str] = []
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                text = content.get("text")
                if isinstance(text, str):
                    chunks.append(text)
    if chunks:
        return "".join(chunks)

    for choice in body.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
    if chunks:
        return "".join(chunks)

    status = body.get("status") or "unknown"
    raise ProviderError(f"no text in the provider response (status={status})")


def _load_json(text: str) -> dict:
    """Parse JSON, tolerating code fences and prose around the object."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ProviderError("the model did not return a JSON object") from None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ProviderError(f"the model did not return valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProviderError("the model returned JSON that is not an object")
    return parsed
