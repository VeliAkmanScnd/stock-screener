"""TradingView deep-history helpers for authenticated FX/VIOP backtests."""

from app.services.tv_history import TV_RESOLUTIONS, resolve_tv_auth_token


def test_native_short_resolutions_are_mapped():
    assert TV_RESOLUTIONS["3m"] == "3"
    assert TV_RESOLUTIONS["7m"] == "7"
    assert TV_RESOLUTIONS["10m"] == "10"
    assert TV_RESOLUTIONS["5m"] == "5"


def test_resolve_tv_auth_token_prefers_locale_page_with_jwt(monkeypatch=None):
    # Lightweight stub without pytest monkeypatch dependency.
    import app.services.tv_history as tv_history

    class FakeResponse:
        def __init__(self, text):
            self.text = text

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None):
            if "tr.tradingview.com" in url:
                return FakeResponse(
                    '{"auth_token":"jwt-token-here","username":"veliakman","id":1986712,"pro_plan":"pro"}'
                )
            return FakeResponse('{"username":"Guest","id":8,"pro_plan":"pro"}')

    original = tv_history.httpx.Client
    tv_history.httpx.Client = FakeClient
    try:
        info = resolve_tv_auth_token(session="abc", session_sign="sign")
        assert info is not None
        assert info["auth_token"] == "jwt-token-here"
        assert info["username"] == "veliakman"
        assert "tr.tradingview.com" in info["source"]
    finally:
        tv_history.httpx.Client = original
