"""T-1.2: a minimal Jira Cloud REST client (credential validation only so far).

Auth is HTTP Basic ``email:apiToken`` over HTTPS. The site is restricted to
``*.atlassian.net`` so a user-supplied URL can never make the server call an
arbitrary host (SSRF). Errors reuse the shared ``Source*`` taxonomy, so the
pipeline and the failure notices need no Jira-specific handling.
"""

import logging
import random
import re
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from app.sources.base import (
    InvalidSourceRef,
    SourceAPIError,
    SourceRateLimited,
    SourceUnauthorized,
)

logger = logging.getLogger(__name__)

SITE_SUFFIX = ".atlassian.net"

#: Fields the import needs; asking for fewer keeps pages small.
ISSUE_FIELDS = [
    "summary",
    "description",
    "status",
    "assignee",
    "issuetype",
    "priority",
    "created",
    "updated",
    "project",
]
PAGE_SIZE = 100
#: Hard stop for the search loop (see ``iter_issues``): 100 x 500 = 50k issues.
MAX_PAGES = 500

#: Jira project keys, matched with ``fullmatch`` (``$`` would let a trailing newline
#: through). Checked before a key is put in JQL.
PROJECT_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,254}")


def normalize_site_url(raw: str) -> str:
    """``acme``-style input becomes ``https://acme.atlassian.net``.

    Adds a missing scheme, drops any path/query/port-less trailing parts, and
    requires an ``*.atlassian.net`` host. Raises ``InvalidSourceRef``.
    """
    text = raw.strip()
    if not text:
        raise InvalidSourceRef("Enter your Jira site URL, e.g. https://acme.atlassian.net")
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    label = host.removesuffix(SITE_SUFFIX)
    try:
        has_port = parts.port is not None
    except ValueError:
        # e.g. a non-numeric or out-of-range port segment.
        raise InvalidSourceRef(
            "Enter a Jira Cloud site URL of the form https://<site>.atlassian.net"
        )
    if (
        parts.scheme != "https"
        or has_port
        or parts.username
        or not host.endswith(SITE_SUFFIX)
        or not label
        or "." in label
    ):
        raise InvalidSourceRef(
            "Enter a Jira Cloud site URL of the form https://<site>.atlassian.net"
        )
    return f"https://{host}"


class JiraClient:
    def __init__(
        self,
        site_url: str,
        email: str,
        api_token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15,
        max_retries: int = 3,
        max_wait: float = 30,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.site_url = site_url
        self._max_retries = max_retries
        #: Longest a request thread will wait out a rate limit. A longer
        #: Retry-After is reported instead, so the sync pauses (and the schedule
        #: tries again later) rather than parking a worker for minutes.
        self._max_wait = max_wait
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=site_url,
            auth=(email, api_token),
            headers={"Accept": "application/json"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def validate(self) -> str:
        """The authenticated user's display name. Raises ``Source*`` on failure."""
        try:
            response = self._http.get("/rest/api/3/myself")
        except httpx.HTTPError as error:
            raise SourceAPIError("Could not reach Jira. Check the site URL.") from error
        if response.status_code in (401, 403):
            raise SourceUnauthorized("Jira rejected the email or API token.")
        if response.status_code == 429:
            raise SourceRateLimited(float(response.headers.get("Retry-After", 30)))
        if response.status_code != 200:
            # A wrong site name usually lands here (redirect/404), not on a 401.
            raise SourceAPIError(
                f"Jira answered with an unexpected status ({response.status_code}). "
                "Check the site URL."
            )
        try:
            return str(response.json().get("displayName") or "Jira user")
        except ValueError as error:
            raise SourceAPIError("Jira returned an unreadable response.") from error

    @staticmethod
    def _backoff(attempt: int) -> float:
        """1s, 2s, 4s... capped at 30s, with jitter so syncs do not retry in step."""
        return min(30.0, 2.0**attempt) * random.uniform(0.5, 1.0)

    def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        """One request, with Jira's failures mapped onto the ``Source*`` errors.

        Transient failures are retried up to ``max_retries`` times: a 429 waits
        for ``Retry-After`` (or backs off if it is absent), a 5xx or a network
        error backs off. 401/403 are never retried: the token is dead and
        re-asking only burns rate limit.
        """
        for attempt in range(self._max_retries + 1):
            last = attempt == self._max_retries
            try:
                response = self._http.request(method, path, **kwargs)
            except httpx.HTTPError as error:
                if last:
                    raise SourceAPIError("Could not reach Jira.") from error
                self._sleep(self._backoff(attempt))
                continue
            status = response.status_code
            if status in (401, 403):
                raise SourceUnauthorized("Jira rejected the stored credentials.")
            if status == 429:
                try:
                    wait = float(response.headers["Retry-After"])
                except (KeyError, ValueError):
                    wait = self._backoff(attempt)
                if last or wait > self._max_wait:
                    raise SourceRateLimited(wait)
                logger.info("jira rate limited; waiting %.0fs", wait)
                self._sleep(wait)
                continue
            if status >= 500:
                if last:
                    raise SourceAPIError(f"Jira answered {status} for {path}.")
                self._sleep(self._backoff(attempt))
                continue
            if status != 200:
                raise SourceAPIError(f"Jira answered {status} for {path}.")
            try:
                return response.json()
            except ValueError as error:
                raise SourceAPIError("Jira returned an unreadable response.") from error
        raise AssertionError("unreachable")  # the loop always returns or raises

    def user_timezone(self) -> ZoneInfo | timezone:
        """The token owner's time zone. JQL date literals are read in it, so the
        sync cursor has to be written in it too. UTC if Jira gives none/unknown."""
        name = self._json("GET", "/rest/api/3/myself").get("timeZone")
        try:
            return ZoneInfo(name) if name else timezone.utc
        except (KeyError, ValueError):
            return timezone.utc

    def list_projects(self) -> list[dict[str, str]]:
        """Every project the token can browse, as ``{"key", "name"}``."""
        projects: list[dict[str, str]] = []
        start = 0
        while True:
            page = self._json(
                "GET",
                "/rest/api/3/project/search",
                params={"startAt": start, "maxResults": 50},
            )
            values = page.get("values", [])
            projects += [{"key": p["key"], "name": p.get("name", p["key"])} for p in values]
            if page.get("isLast", True) or not values:
                return projects
            start += len(values)

    def iter_issues(self, jql: str) -> Iterator[dict[str, Any]]:
        """Yield every issue matching ``jql``, one page at a time.

        ``/search/jql`` pages with an opaque ``nextPageToken`` and has no total,
        so pages are fetched in order. There is a known Jira bug where the token
        repeats or ``isLast`` is never set; a repeated token, a page whose issue
        keys equal the previous page's, or hitting ``MAX_PAGES`` all mean the
        search never reliably finished, so each raises ``SourceAPIError``
        instead of returning what was read so far. Letting the caller believe
        pagination completed would mark the sync successful and advance its
        cursor past issues this run never actually fetched, silently skipping
        them for good; raising fails the sync and leaves the cursor where it
        was; the (idempotent) retry starts from the same point.
        """
        token: str | None = None
        seen_tokens: set[str] = set()
        previous_keys: list[str] | None = None
        for _ in range(MAX_PAGES):
            body: dict[str, Any] = {
                "jql": jql,
                "fields": ISSUE_FIELDS,
                "maxResults": PAGE_SIZE,
            }
            if token:
                body["nextPageToken"] = token
            page = self._json("POST", "/rest/api/3/search/jql", json=body)
            issues = page.get("issues", [])
            keys = [issue.get("key") for issue in issues]
            if previous_keys is not None and keys and keys == previous_keys:
                logger.warning("Jira search repeated a page; failing the sync")
                raise SourceAPIError("Jira repeated the same page of issues mid-sync.")
            yield from issues
            previous_keys = keys
            token = page.get("nextPageToken")
            if page.get("isLast", not token) or not token:
                return
            if token in seen_tokens:
                logger.warning("Jira search repeated a page token; failing the sync")
                raise SourceAPIError("Jira repeated a pagination token mid-sync.")
            seen_tokens.add(token)
        logger.warning("Jira search hit the %d-page cap; failing the sync", MAX_PAGES)
        raise SourceAPIError(f"Jira search did not finish within {MAX_PAGES} pages.")


def initial_jql(project_keys: list[str]) -> str:
    """The first-import query. Keys are validated so they cannot alter the JQL."""
    if not project_keys or not all(PROJECT_KEY.fullmatch(k) for k in project_keys):
        raise InvalidSourceRef("Select at least one valid Jira project.")
    quoted = ", ".join(f'"{key}"' for key in project_keys)
    return f"project in ({quoted}) ORDER BY updated ASC"


#: Subtracted from the cursor so an issue updated in the same minute as the last
#: sync (JQL is minute-granular) is not missed. Re-reading it is harmless: the
#: import is an upsert.
SYNC_OVERLAP = timedelta(minutes=5)


def incremental_jql(
    project_keys: list[str], since: datetime, tz: ZoneInfo | timezone
) -> str:
    """Issues updated since ``since`` (minus the overlap), in the Jira user's zone."""
    base = initial_jql(project_keys).removesuffix(" ORDER BY updated ASC")
    cutoff = (since - SYNC_OVERLAP).astimezone(tz).strftime("%Y/%m/%d %H:%M")
    return f'{base} AND updated >= "{cutoff}" ORDER BY updated ASC'
