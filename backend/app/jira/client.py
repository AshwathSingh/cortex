"""T-1.2: a minimal Jira Cloud REST client (credential validation only so far).

Auth is HTTP Basic ``email:apiToken`` over HTTPS. The site is restricted to
``*.atlassian.net`` so a user-supplied URL can never make the server call an
arbitrary host (SSRF). Errors reuse the shared ``Source*`` taxonomy, so the
pipeline and the failure notices need no Jira-specific handling.
"""

from urllib.parse import urlsplit

import httpx

from app.sources.base import (
    InvalidSourceRef,
    SourceAPIError,
    SourceRateLimited,
    SourceUnauthorized,
)

SITE_SUFFIX = ".atlassian.net"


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
    if (
        parts.scheme != "https"
        or parts.port is not None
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
    ):
        self.site_url = site_url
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
