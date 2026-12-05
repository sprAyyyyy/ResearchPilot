"""HTTP client for fixed academic endpoints in a trusted operator environment."""

import ssl
from os import environ

import httpx

ACADEMIC_HTTP_ENV = ("HTTPS_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR")


def academic_http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    # Mock transports must remain isolated even on an executor with a real proxy.
    if transport is not None:
        return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False)

    proxy_url, cafile, capath = (environ.get(name) or None for name in ACADEMIC_HTTP_ENV)
    try:
        verify = ssl.create_default_context(cafile=cafile, capath=capath) if cafile or capath else True
        proxy = None
        if proxy_url:
            url = httpx.URL(proxy_url)
            if url.scheme not in ("http", "https") or not url.host:
                raise ValueError
            proxy = httpx.Proxy(url, ssl_context=verify if url.scheme == "https" and verify is not True else None)
        return httpx.AsyncClient(proxy=proxy, verify=verify, trust_env=False, follow_redirects=False)
    except (ValueError, OSError, httpx.InvalidURL):
        raise ValueError("Invalid academic HTTP configuration") from None
