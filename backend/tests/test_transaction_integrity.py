"""Transactions must survive CSV imports, summaries and chat receipts unchanged."""

from decimal import Decimal

import pytest

from app.api.routes.conversations import TransactionCsvImportCreate
from app.api.routes.transactions import router


@pytest.fixture
def client(api_client):
    client, _, _ = api_client
    client.app.include_router(router, prefix="/api/transactions")
    return client


def test_zero_filled_bank_columns_keep_income_and_detect_conflicts(client):
    response = client.post("/api/transactions/import/csv", json={"csv_text": (
        "Posted Date;Debit;Credit;Narration\n"
        "23/08/2026;0.00;₹1,23,456.50;Salary\n"
        "23/08/2026;Rs. 400.00;0;Dinner\n"
        "24/08/2026;50;75;Ambiguous\n"
        ";19;0;Missing date\n"
    )})
    assert response.status_code == 200
    data = response.json()
    assert (data["imported_count"], data["skipped_count"]) == (2, 2)
    assert [(Decimal(row["amount"]), row["currency"]) for row in data["imported_preview"]] == [
        (Decimal("123456.50"), "INR"), (Decimal("-400"), "INR"),
    ]
    assert "debit and credit" in data["sample_errors"][0]
    assert "missing date" in data["sample_errors"][1]
    summary = client.get("/api/transactions/summary/monthly?year=2026&month=8")
    assert summary.json() == {"year": 2026, "month": 8, "currency": "INR", "total_expenses": "400.00"}


def test_invalid_values_skip_only_the_bad_rows_and_preview_fits_chat(client):
    description = "x" * 550
    rows = [
        "date,amount,category,description,currency",
        f"2026-08-23,-20.25,Food,{description}, inr ",
        "2026-08-23,-1,500,Food,Dinner,INR",  # unquoted thousands separator
        "2026-08-23,₹1,Food,Dinner,USD",
        "2026-08-23,-4,Food,Dinner,INVALIDCODE",
        f"2026-08-23,-5,{'x' * 65},Dinner,INR",
        *(f"2026-08-23,{value},Food,Dinner,INR" for value in (
            "NaN", "Infinity", "1e999", "1000000000000", "1.234", '"1,23"', "1₹2", "(100", "",
        )),
    ]
    response = client.post("/api/transactions/import/csv", json={"csv_text": "\n".join(rows)})
    assert response.status_code == 200
    data = response.json()
    assert (data["imported_count"], data["skipped_count"]) == (1, len(rows) - 2)
    assert data["imported_preview"][0]["currency"] == "INR"
    receipt = TransactionCsvImportCreate(
        filename="sample.csv", preview=data.pop("imported_preview"), **data,
    )
    assert receipt.sample_errors
    assert client.get("/api/transactions").json()[0]["description"] == description


def test_malformed_csv_never_commits_a_partial_import(client):
    for text in (
        'date,amount,description\n2026-08-23,110,First\n2026-08-23,19,"Unclosed\n',
        "date,amount,Amount\n2026-08-23,-100,10\n",
        "date,amount,description\n2026-08-23,19," + "x" * 140000,
    ):
        response = client.post("/api/transactions/import/csv", json={"csv_text": text})
        assert response.status_code == 422
        assert "CSV" in response.json()["detail"]
    assert client.get("/api/transactions").json() == []


def test_row_limit_is_visible_and_can_be_increased_without_double_counting(client):
    csv_text = (
        "\ufeffdate,amount,category,description\r\n"
        '2026-12-01,"-1,299.50 INR",Shopping,"Shoes, boots"\r\n'
        '2026-12-01,"-1,299.50 INR",Shopping,"Shoes, boots"\r\n'
        '2027-01-01,"-1,299.50 INR",Shopping,"Shoes, boots"\r\n'
    )
    endpoint = "/api/transactions/import/csv"
    first = client.post(endpoint, json={"csv_text": csv_text, "max_rows": 1}).json()
    assert (first["imported_count"], first["skipped_count"]) == (1, 2)
    assert "limit" in first["sample_errors"][0]
    second = client.post(endpoint, json={"csv_text": csv_text}).json()
    assert (second["imported_count"], second["duplicate_rows_skipped"]) == (2, 1)
    summary = client.get("/api/transactions/summary/monthly?year=2026&month=12").json()
    assert summary == {"year": 2026, "month": 12, "currency": "INR", "total_expenses": "2599.00"}


@pytest.mark.parametrize("invalid", [
    {"amount": "1000000000000"}, {"amount": "0.125"}, {"category": "x" * 65},
    {"currency": " "}, {"currency": "DOLLARS_US"}, {"description": "first\0second"},
])
def test_transaction_create_matches_database_limits(client, invalid):
    payload = {"occurred_on": "2026-08-24", "amount": "-12.25", **invalid}
    assert client.post("/api/transactions", json=payload).status_code == 422
    assert client.get("/api/transactions").json() == []


def test_monthly_expenses_handle_case_and_spacing_without_mixing_currencies(client):
    for amount, currency in [("-4.20", " inr "), ("-10.00", "INR"), ("-5.00", "USD")]:
        response = client.post("/api/transactions", json={
            "occurred_on": "2026-08-24", "amount": amount, "currency": currency,
        })
        assert response.status_code == 200
    endpoint = "/api/transactions/summary/monthly?year=2026&month=8"
    assert client.get(endpoint).status_code == 422
    assert client.get(endpoint + "&currency=INR").json()["total_expenses"] == "14.20"
    assert client.get(endpoint + "&currency=%20%20%20").status_code == 422
