from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.routes.portfolio import router


@pytest.fixture
def client(api_client):
    client, _, _ = api_client
    client.app.include_router(router, prefix="/api/portfolio")
    return client


HOLDINGS = "/api/portfolio/holdings"
SUMMARY = "/api/portfolio/summary"
HOLDING = {"symbol": "MSFT", "quantity": "2", "average_cost": "100.00", "currency": "USD"}


@pytest.mark.parametrize("invalid", [
    {"symbol": "   "}, {"symbol": "A B"}, {"symbol": "^"}, {"symbol": "MSFT/US"},
    {"symbol": "A..B"}, {"symbol": "M$FT"}, {"currency": "   "}, {"currency": "US$"},
    {"currency": "US"}, {"currency": "123"}, {"average_cost": "0.00001"},
    {"quantity": "0.000000001"}, {"quantity": "10000000000"}, {"average_cost": "100000000000000"},
])
def test_holding_errors_do_not_create_unusable_rows(client, invalid):
    response = client.post(HOLDINGS, json={**HOLDING, **invalid})
    assert response.status_code == 422
    assert client.get(HOLDINGS).json() == []


@pytest.mark.parametrize("symbol", ["BRK-B", "RELIANCE.NS", "M&M.NS", "BTC-USD", "^NSEI", "EURUSD=X", "0700.HK"])
def test_symbol_formats_normalize_and_merge_positions(client, symbol):
    first = client.post(HOLDINGS, json={**HOLDING, "symbol": f" {symbol.lower()} ", "currency": " usd "})
    assert first.status_code == 201
    assert first.json()["symbol"] == symbol
    assert first.json()["currency"] == "USD"
    second = client.post(HOLDINGS, json={**HOLDING, "symbol": symbol, "quantity": "1", "average_cost": "110"})
    assert second.status_code == 201
    row, = client.get(HOLDINGS).json()
    assert Decimal(row["quantity"]) == Decimal("3")
    assert Decimal(row["average_cost"]) == Decimal("103.3333")


def test_merged_quantity_overflow_preserves_the_saved_position(client):
    first = client.post(HOLDINGS, json={**HOLDING, "quantity": "9000000000"})
    assert first.status_code == 201
    second = client.post(HOLDINGS, json={**HOLDING, "quantity": "1000000000"})
    assert second.status_code == 422
    assert client.get(HOLDINGS).json() == [first.json()]


@pytest.mark.parametrize("quote", [
    {"currentPrice": -1}, {"regularMarketPrice": 0}, {"currentPrice": float("nan")},
    {"currentPrice": float("inf")}, {"currentPrice": "1e9999999"}, {"currentPrice": "invalid"},
    {"currentPrice": 123, "currency": "EUR"}, {"currentPrice": 123, "symbol": "AAPL"},
])
def test_bad_quote_keeps_cost_basis_without_inventing_a_valuation(client, monkeypatch, quote):
    ticker = SimpleNamespace(info={"currency": "USD", **quote})
    monkeypatch.setattr("app.api.routes.portfolio.get_ticker", lambda symbol: ticker)
    client.post(HOLDINGS, json=HOLDING)
    row, = client.get(SUMMARY).json()
    assert Decimal(row["cost_basis"]) == Decimal("200")
    for field in ("last_price", "market_value", "unrealized_profit", "unrealized_profit_pct"):
        assert row[field] is None


def test_valid_secondary_price_when_primary_quote_is_malformed(client, monkeypatch):
    ticker = SimpleNamespace(info={"currency": " usd ", "currentPrice": "NaN", "regularMarketPrice": "125.50"})
    monkeypatch.setattr("app.api.routes.portfolio.get_ticker", lambda symbol: ticker)
    client.post(HOLDINGS, json=HOLDING)
    row, = client.get(SUMMARY).json()
    assert Decimal(row["last_price"]) == Decimal("125.50")
    assert Decimal(row["market_value"]) == Decimal("251")
    assert Decimal(row["unrealized_profit"]) == Decimal("51")
    assert Decimal(row["unrealized_profit_pct"]) == Decimal("25.50")
