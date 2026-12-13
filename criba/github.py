"""Minimal GitHub REST client over urllib (CONTRACT §5.1).

The HTTP transport is a callable `transport(method, url, headers) -> Response`
so tests can inject a fake one. A transport raises `OSError` (or
`http.client.HTTPException`) when the connection fails and must not follow
redirects: the client handles 302 itself.
"""

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

API_BASE = "https://api.github.com"
API_VERSION = "2026-03-10"
USER_AGENT = "criba"
TIMEOUT_S = 60
MAX_ATTEMPTS = 5
BACKOFF_START_S = 60

_LINK_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class GitHubError(Exception):
    """Unexpected API answer, or retries exhausted (exit code 1)."""


class NetworkError(GitHubError):
    """The connection itself failed."""


@dataclass
class Response:
    status: int
    headers: dict[str, str] = field(default_factory=dict)  # lower-case names
    body: bytes = b""

    def json(self):
        return json.loads(self.body)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibTransport:
    """Real transport. Redirects are returned, not followed."""

    def __init__(self, timeout: float = TIMEOUT_S):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def __call__(self, method: str, url: str, headers: dict[str, str]) -> Response:
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return Response(resp.status, _lower(resp.headers), resp.read())
        except urllib.error.HTTPError as e:
            with e:
                return Response(e.code, _lower(e.headers), e.read())


def _lower(headers) -> dict[str, str]:
    return {k.lower(): v for k, v in headers.items()} if headers is not None else {}


def next_link(link_header: str | None) -> str | None:
    """URL of `rel="next"` in a `Link` header, or None."""
    if not link_header:
        return None
    for part in link_header.split(","):
        m = _LINK_NEXT.search(part)
        if m:
            return m.group(1)
    return None


def api_url(path: str, params: dict | None = None) -> str:
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params, safe=":")
    return url


class Client:
    """Serial GitHub client honouring the rate limits of CONTRACT §5.1."""

    def __init__(self, token: str, transport=None, sleep=time.sleep, clock=time.time):
        self.token = token
        self.transport = transport if transport is not None else UrllibTransport()
        self.sleep = sleep
        self.clock = clock
        self._remaining: int | None = None
        self._reset: float | None = None
        self.requests = 0

    def _api_headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": API_VERSION,
        }

    def _send(self, url: str, headers: dict[str, str]) -> Response:
        self.requests += 1
        try:
            return self.transport("GET", url, headers)
        except (OSError, http.client.HTTPException) as e:
            raise NetworkError(f"GET {url}: {e}") from e

    def _wait_for_quota(self) -> None:
        if self._remaining == 0 and self._reset is not None:
            delay = self._reset - self.clock()
            if delay > 0:
                self.sleep(delay + 1)
            self._remaining = None

    def _note_quota(self, headers: dict[str, str]) -> None:
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        if remaining is not None and remaining.isdigit():
            self._remaining = int(remaining)
        if reset is not None and reset.isdigit():
            self._reset = float(reset)

    def request(self, url: str) -> Response:
        """Authenticated GET of an API URL with rate-limit waits and retries.

        Returns any response that is not a rate-limit refusal (403/429);
        callers decide what other statuses mean.
        """
        backoff = BACKOFF_START_S
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._wait_for_quota()
            resp = self._send(url, self._api_headers())
            self._note_quota(resp.headers)
            if resp.status not in (403, 429):
                return resp
            if attempt == MAX_ATTEMPTS:
                break
            retry_after = resp.headers.get("retry-after", "")
            if retry_after.isdigit():
                self.sleep(int(retry_after))
            elif self._remaining == 0 and self._reset is not None:
                continue  # _wait_for_quota sleeps until the reset
            else:
                self.sleep(backoff)
                backoff *= 2
        raise GitHubError(f"GET {url}: HTTP {resp.status} after {MAX_ATTEMPTS} attempts")

    def get_json(self, url: str):
        resp = self.request(url)
        if resp.status != 200:
            raise GitHubError(f"GET {url}: HTTP {resp.status}")
        try:
            return resp.json()
        except ValueError as e:
            raise GitHubError(f"GET {url}: invalid JSON") from e

    def paginate(self, url: str, key: str, cap: int | None = None) -> tuple[list, int | None]:
        """Follow `Link: rel="next"`; return the items under `key` of every
        page and the `total_count` of the first page. With `cap`, stop after
        the first page when `total_count >= cap` (the caller will split the
        query, so the remaining pages are not worth asking for)."""
        items: list = []
        total = None
        next_url: str | None = url
        while next_url:
            resp = self.request(next_url)
            if resp.status != 200:
                raise GitHubError(f"GET {next_url}: HTTP {resp.status}")
            try:
                data = resp.json()
            except ValueError as e:
                raise GitHubError(f"GET {next_url}: invalid JSON") from e
            if total is None:
                total = data.get("total_count")
            items.extend(data.get(key) or [])
            if cap is not None and total is not None and total >= cap:
                break
            next_url = next_link(resp.headers.get("link"))
        return items, total

    def check_access(self) -> dict:
        """`GET /rate_limit`; raises NetworkError when there is no network."""
        return self.get_json(api_url("/rate_limit"))

    def get_redirected(self, url: str) -> bytes | None:
        """Body behind an API URL that answers 302 to a short-lived link
        (job logs, tarballs). The link is fetched at once and without
        `Authorization`. Returns None if the resource no longer exists
        (404/410)."""
        resp = self.request(url)
        if resp.status == 200:
            return resp.body
        if resp.status in (404, 410):
            return None
        if resp.status not in (301, 302, 303, 307, 308):
            raise GitHubError(f"GET {url}: HTTP {resp.status}")
        location = resp.headers.get("location")
        if not location:
            raise GitHubError(f"GET {url}: redirect without Location")
        blob = self._send(location, {"User-Agent": USER_AGENT})
        if blob.status in (404, 410):
            return None
        if blob.status != 200:
            raise GitHubError(f"GET redirect of {url}: HTTP {blob.status}")
        return blob.body

    def get_log(self, url: str) -> bytes | None:
        """Text log of a job. GitHub answers 302 to a link that expires in a
        minute. Returns None if the log no longer exists (404/410)."""
        return self.get_redirected(url)

    def get_json_or_none(self, url: str, missing=(404, 422)):
        """Like `get_json`, but None when the status is in `missing`."""
        resp = self.request(url)
        if resp.status in missing:
            return None
        if resp.status != 200:
            raise GitHubError(f"GET {url}: HTTP {resp.status}")
        try:
            return resp.json()
        except ValueError as e:
            raise GitHubError(f"GET {url}: invalid JSON") from e
