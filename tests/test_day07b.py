import asyncio

import httpx
import pytest

from researchpilot.academic_http import academic_http_client


def test_academic_https_uses_configured_loopback_proxy(monkeypatch):
    async def check():
        requests = []

        async def proxy(reader, writer):
            try:
                requests.append((await reader.readuntil(b"\r\n\r\n")).splitlines()[0])
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(proxy, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
            monkeypatch.setenv("NO_PROXY", "*")
            monkeypatch.delenv("SSL_CERT_FILE", raising=False)
            monkeypatch.delenv("SSL_CERT_DIR", raising=False)
            async with academic_http_client() as client:
                with pytest.raises(httpx.ProxyError):
                    await client.get("https://researchpilot.invalid", timeout=2)
        assert requests == [b"CONNECT researchpilot.invalid:443 HTTP/1.1"]

    asyncio.run(check())


def test_invalid_ca_fails_closed_but_mock_is_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing-ca.pem"))
    with pytest.raises(ValueError, match="^Invalid academic HTTP configuration$"):
        academic_http_client()

    async def check():
        def respond(request):
            assert request.url.host == "researchpilot.invalid"
            return httpx.Response(302, headers={"Location": "https://redirect.invalid"})

        async with academic_http_client(httpx.MockTransport(respond)) as client:
            response = await client.get("https://researchpilot.invalid")
            assert response.status_code == 302

    asyncio.run(check())


def test_proposed_grant_and_billing_blocker(monkeypatch, tmp_path, capsys):
    from datetime import date
    from decimal import Decimal
    from importlib.util import find_spec
    import sys

    if any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph", "mcp")):
        pytest.skip("requires the full application profile")

    from researchpilot.application import live

    today = date.today()
    grant = live._proposed_grant(today, today, today)
    cost_per_attempt = grant.price.cost(grant.input_token_bound, grant.output_tokens)
    assert cost_per_attempt == Decimal("0.309216")
    assert cost_per_attempt * grant.attempts_per_run == Decimal("2.473728")
    assert cost_per_attempt * grant.attempts_per_run * grant.max_runs == Decimal("4.947456")
    assert grant.budget_usd == Decimal("5.00")

    output = tmp_path / "output"
    journal = tmp_path / "journal.sqlite3"
    monkeypatch.setenv("RESEARCHPILOT_LIVE_JOURNAL", str(journal))
    for name in ("PRICE", "QUOTA", "INPUT_BOUND"):
        monkeypatch.setenv(f"RESEARCHPILOT_{name}_VERIFIED_ON", today.isoformat())
    monkeypatch.setattr(sys, "argv", ["live", "--run", "1", "--output", str(output)])
    monkeypatch.setattr(live, "ResearchService", lambda **_: pytest.fail("service must remain disabled"))
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "academic_input_bound_unverified" in capsys.readouterr().err
    assert not journal.exists()
    assert not output.exists()
