from app.consumer import _process_intent
from app.publisher import publish_execution


def test_publisher_sets_kotak_broker(monkeypatch):
    captured = {}

    class Redis:
        def xadd(self, stream, fields):
            captured["stream"] = stream
            captured["fields"] = fields
            return "1-0"

    monkeypatch.setattr("app.publisher.get_redis", lambda: Redis())
    published = publish_execution(
        {
            "order_id": "55",
            "signal_id": "sig",
            "strategy_id": "SN",
            "security_id": "7",
            "side": "BUY",
            "quantity": 20,
            "fill_price": 3.5,
            "status": "FILLED",
            "fill_type": "FULL",
            "price_source": "AVERAGE_TRADED_PRICE",
        },
        start_time=0,
    )
    assert captured["stream"] == "stream:executions"
    assert captured["fields"]["broker_id"] == "kotak_sandbox"
    assert published["broker_id"] == "kotak_sandbox"
    assert captured["fields"]["fill_price"] == "3.5"


def test_consumer_skips_processed_signal(monkeypatch):
    acks = []
    monkeypatch.setattr("app.consumer.is_already_processed", lambda signal_id: True)
    monkeypatch.setattr("app.consumer.dispatch_order", lambda intent: (_ for _ in ()).throw(AssertionError("dispatched")))

    class Redis:
        def xack(self, stream, group, msg_id):
            acks.append((stream, group, msg_id))

    _process_intent(Redis(), "9-0", {"signal_id": "sig", "strategy_id": "SN"})
    assert acks == [("stream:order_intents_kotak_sandbox", "toe_kotak_group", "9-0")]


def test_consumer_publishes_then_marks(monkeypatch):
    calls = []
    monkeypatch.setattr("app.consumer.is_already_processed", lambda signal_id: False)
    monkeypatch.setattr(
        "app.consumer.dispatch_order",
        lambda intent: {"signal_id": intent["signal_id"], "status": "FILLED", "order_id": "1", "fill_price": 1},
    )
    monkeypatch.setattr("app.consumer.publish_execution", lambda payload, start: calls.append("publish") or payload)
    monkeypatch.setattr("app.consumer.log_execution", lambda *a, **k: calls.append("audit"))
    monkeypatch.setattr("app.consumer.mark_processed", lambda signal_id: calls.append(("mark", signal_id)))

    class Redis:
        def xack(self, stream, group, msg_id):
            calls.append("ack")

    _process_intent(Redis(), "1-0", {"signal_id": "sig-2", "strategy_id": "SN", "underlying": "SENSEX"})
    assert calls == ["publish", "audit", ("mark", "sig-2"), "ack"]


def test_halted_entry_intent_is_rejected_without_place(monkeypatch):
    dispatched = []
    published = []
    acks = []

    class Redis:
        def get(self, key):
            assert key == "desk:trading_enabled"
            return "0"

        def xack(self, stream, group, msg_id):
            acks.append(msg_id)

    monkeypatch.setattr("app.consumer.is_already_processed", lambda signal_id: False)
    monkeypatch.setattr(
        "app.consumer.dispatch_order",
        lambda intent: dispatched.append(intent) or (_ for _ in ()).throw(AssertionError("dispatched")),
    )
    monkeypatch.setattr(
        "app.consumer.publish_execution",
        lambda payload, start: published.append(payload) or payload,
    )
    monkeypatch.setattr("app.consumer.log_execution", lambda *a, **k: None)
    monkeypatch.setattr("app.consumer.mark_processed", lambda signal_id: None)

    _process_intent(
        Redis(),
        "3-0",
        {"signal_id": "sig-halt-entry", "strategy_id": "SN", "order_class": "ENTRY"},
    )
    assert dispatched == []
    assert published[0]["rejection_reason"] == "account_disabled"
    assert published[0]["status"] == "REJECTED"
    assert acks == ["3-0"]


def test_halted_exit_intent_still_dispatches(monkeypatch):
    calls = []

    class Redis:
        def get(self, key):
            assert key == "desk:trading_enabled"
            return "0"

        def xack(self, stream, group, msg_id):
            calls.append("ack")

    monkeypatch.setattr("app.consumer.is_already_processed", lambda signal_id: False)
    monkeypatch.setattr(
        "app.consumer.dispatch_order",
        lambda intent: calls.append(("dispatch", intent["order_class"]))
        or {"signal_id": intent["signal_id"], "status": "FILLED", "order_id": "1", "fill_price": 1},
    )
    monkeypatch.setattr("app.consumer.publish_execution", lambda payload, start: calls.append("publish") or payload)
    monkeypatch.setattr("app.consumer.log_execution", lambda *a, **k: calls.append("audit"))
    monkeypatch.setattr("app.consumer.mark_processed", lambda signal_id: calls.append(("mark", signal_id)))

    intent = {
        "signal_id": "sig-halt-exit",
        "strategy_id": "SN",
        "order_class": "EXIT",
        "order_tag": "MaxLossAutoSquareOff",
    }
    _process_intent(Redis(), "4-0", intent)
    assert calls[0] == ("dispatch", "EXIT")
    assert calls[1:] == ["publish", "audit", ("mark", "sig-halt-exit"), "ack"]
