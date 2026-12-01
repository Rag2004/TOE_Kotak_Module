from unittest.mock import MagicMock, patch

from app.broker import KotakBroker, _margin_amounts, to_neo_order


def test_option_buy_maps_to_neo_fields():
    payload = to_neo_order(
        {
            "signal_id": "sig-1",
            "side": "BUY",
            "quantity": "20",
            "order_type": "LIMIT",
            "limit_price": "12.5",
            "segment": "BSE_FNO",
            "product_type": "INTRADAY",
            "validity": "DAY",
        },
        "SENSEX24OCT79800PE",
    )
    assert payload["exchange_segment"] == "bse_fo"
    assert payload["transaction_type"] == "B"
    assert payload["order_type"] == "L"
    assert payload["product"] == "MIS"
    assert payload["trading_symbol"] == "SENSEX24OCT79800PE"
    assert payload["price"] == "12.50"
    assert payload["tag"] == "sig-1"
    assert payload["quantity"] == "20"


def test_margin_amounts_prefer_order_margin_when_required_is_zero():
    required, available = _margin_amounts(
        {"data": {"reqdMrgn": "0", "ordMrgn": "15.50", "avlMrgn": "0", "avlCash": "38.19"}}
    )
    assert required == 15.5
    assert available == 38.19


def test_check_margin_uses_instrument_token_and_ltp_for_market():
    client = MagicMock()
    client.margin_required.return_value = {"data": {"ordMrgn": "10", "avlCash": "100"}}
    session = MagicMock()
    session.ensure.return_value = client
    broker = KotakBroker(session)
    with patch("app.config.settings.TOE_KOTAK_SKIP_MARGIN_CHECK", False):
        result = broker.check_margin(
            {
                "side": "BUY",
                "quantity": "20",
                "order_type": "MARKET",
                "segment": "BSE_FNO",
                "ltp": "16.05",
            },
            "SENSEX26N0578800CE",
            instrument_token="1134493",
        )
    kwargs = client.margin_required.call_args.kwargs
    assert kwargs["instrument_token"] == "1134493"
    assert "trading_symbol" not in kwargs
    assert kwargs["price"] == "16.05"
    assert result["sufficient"] is True
    assert result["required"] == 10.0
