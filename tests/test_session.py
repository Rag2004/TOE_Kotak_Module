import pytest

from app.session import KotakSession, SessionError, assert_neo_environment, check_token_and_client_id, totp_code


@pytest.fixture(autouse=True)
def _no_kotak_redis(monkeypatch):
    monkeypatch.setattr("app.session._load_kotak_redis", lambda: None)

_TOKEN = "ec6a746c-e44b-455e-abf2-c13352b2fc45"
_CLIENT = "AB123"


def test_totp_is_six_digits():
    code = totp_code("JBSWY3DPEHPK3PXP", at=1_700_000_000)
    assert len(code) == 6
    assert code.isdigit()


def test_token_and_client_id_shape():
    check_token_and_client_id(_TOKEN, _CLIENT)
    with pytest.raises(SessionError, match="NEO_ACCESS_TOKEN"):
        check_token_and_client_id("not-a-token", _CLIENT)
    with pytest.raises(SessionError, match="NEO_CLIENT_ID"):
        check_token_and_client_id(_TOKEN, "UCC1")


def test_refuses_uat():
    with pytest.raises(SessionError):
        assert_neo_environment("uat")


def test_login_without_session_does_not_call_neo(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr("app.session.settings.NEO_CONSUMER_KEY", _TOKEN)
    monkeypatch.setattr("app.session.settings.NEO_UCC", _CLIENT)
    calls = []

    class Client:
        def totp_login(self, **kwargs):
            calls.append("login")

    session = KotakSession(client_factory=lambda environment: Client())
    with pytest.raises(SessionError, match="not generated"):
        session.login()
    assert calls == []


def test_login_restores_saved_session(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr(
        "app.session._load_kotak_redis",
        lambda: {
            "access_token": _TOKEN,
            "client_id": _CLIENT,
            "trade_token": "trade-token",
            "trade_sid": "sid1",
            "trade_base_url": "https://neo.example",
        },
    )

    class Config:
        edit_token = ""
        edit_sid = ""
        base_url = ""

    class Client:
        def __init__(self):
            self.configuration = Config()

        def totp_login(self, **kwargs):
            raise AssertionError("totp_login should not run")

    built = Client()
    session = KotakSession(client_factory=lambda environment: built)
    session.login()
    assert session.authenticated is True
    assert built.configuration.edit_token == "trade-token"
    assert built.configuration.edit_sid == "sid1"
    assert built.configuration.base_url == "https://neo.example"


@pytest.mark.parametrize(
    ("blank", "label"),
    [("NEO_CONSUMER_KEY", "NEO_ACCESS_TOKEN"), ("NEO_UCC", "NEO_CLIENT_ID")],
)
def test_missing_token_or_client_id_skips_neo(monkeypatch, blank, label):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr("app.session.settings.NEO_CONSUMER_KEY", _TOKEN)
    monkeypatch.setattr("app.session.settings.NEO_UCC", _CLIENT)
    monkeypatch.setattr(f"app.session.settings.{blank}", "")
    monkeypatch.setattr(
        "app.session._load_kotak_redis",
        lambda: {"trade_token": "trade", "trade_sid": "sid1"},
    )
    calls = []

    class Client:
        def __init__(self):
            calls.append("built")
            self.configuration = type("Cfg", (), {})()

    session = KotakSession(client_factory=lambda environment: Client())
    with pytest.raises(SessionError, match=label):
        session.login()
    assert calls == []


def test_login_without_redis_session_skips_secret(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr(
        "app.session._load_kotak_redis",
        lambda: {
            "access_token": _TOKEN,
            "client_id": _CLIENT,
            "mobile": "9999999999",
            "mpin": "1234",
            "totp_secret": "JBSWY3DPEHPK3PXP",
        },
    )
    calls = []

    class Client:
        def totp_login(self, **kwargs):
            calls.append("login")

    session = KotakSession(client_factory=lambda environment: Client())
    with pytest.raises(SessionError, match="not generated"):
        session.login()
    assert calls == []


def test_empty_validate_is_not_used(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr("app.session.settings.NEO_CONSUMER_KEY", _TOKEN)
    monkeypatch.setattr("app.session.settings.NEO_UCC", _CLIENT)

    class Client:
        def totp_login(self, **kwargs):
            raise AssertionError("totp_login should not run")

    session = KotakSession(client_factory=lambda environment: Client())
    with pytest.raises(SessionError, match="not generated"):
        session.login()
    assert session.authenticated is False


def _redis_session(trade_token: str, session_at: str, trade_sid: str = "sid1") -> dict:
    return {
        "access_token": _TOKEN,
        "client_id": _CLIENT,
        "trade_token": trade_token,
        "trade_sid": trade_sid,
        "session_at": session_at,
    }


class _Config:
    def __init__(self):
        self.edit_token = ""
        self.edit_sid = ""
        self.base_url = ""


class _Client:
    def __init__(self):
        self.configuration = _Config()


def test_ensure_reloads_when_redis_session_changes(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    docs = [
        _redis_session("trade-1", "t1"),
        _redis_session("trade-2", "t2", "sid2"),
    ]
    state = {"i": 0}
    monkeypatch.setattr("app.session._load_kotak_redis", lambda: docs[state["i"]])
    session = KotakSession(client_factory=lambda environment: _Client())
    first = session.ensure()
    again = session.ensure()
    assert again is first
    assert first.configuration.edit_token == "trade-1"
    state["i"] = 1
    second = session.ensure()
    assert second is not first
    assert second.configuration.edit_token == "trade-2"
    assert second.configuration.edit_sid == "sid2"


def test_refresh_keeps_a_newer_redis_session(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    docs = [
        _redis_session("trade-1", "t1"),
        _redis_session("trade-2", "t2", "sid2"),
    ]
    state = {"i": 0}
    cleared = []
    monkeypatch.setattr("app.session._load_kotak_redis", lambda: docs[state["i"]])
    monkeypatch.setattr("app.session._clear_trade_session", lambda: cleared.append(True))
    session = KotakSession(client_factory=lambda environment: _Client())
    session.login()
    state["i"] = 1
    session.refresh()
    assert cleared == []
    assert session.client.configuration.edit_token == "trade-2"


def test_refresh_clears_the_rejected_session(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    store = {"doc": _redis_session("trade-1", "t1")}

    def load():
        return dict(store["doc"])

    def clear():
        store["doc"].pop("trade_token", None)
        store["doc"].pop("trade_sid", None)
        store["doc"]["session_at"] = ""

    monkeypatch.setattr("app.session._load_kotak_redis", load)
    monkeypatch.setattr("app.session._clear_trade_session", clear)
    session = KotakSession(client_factory=lambda environment: _Client())
    session.login()
    with pytest.raises(SessionError, match="not generated"):
        session.refresh()
    assert "trade_token" not in store["doc"]


def test_saved_session_does_not_validate_mpin(monkeypatch):
    monkeypatch.setattr("app.session.settings.NEO_ENVIRONMENT", "prod")
    monkeypatch.setattr(
        "app.session._load_kotak_redis",
        lambda: {"access_token": _TOKEN, "client_id": _CLIENT, "trade_token": "trade", "trade_sid": "sid1"},
    )

    class Config:
        edit_token = ""
        edit_sid = ""

    class Client:
        def __init__(self):
            self.configuration = Config()

        def totp_validate(self, **kwargs):
            raise AssertionError("totp_validate should not run")

    session = KotakSession(client_factory=lambda environment: Client())
    session.login()
    assert session.authenticated is True
