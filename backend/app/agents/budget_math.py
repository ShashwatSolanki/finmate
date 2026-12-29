"""Arithmetic for amounts explicitly supplied in the current turn."""
import re
from decimal import Decimal

_AMOUNT = r"((?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3}|\d+)(?:\.\d+)?)(?:\s*(k|m|thousands?|millions?|lakhs?|crores?)\b)?"


def _parse_labeled_amount(message: str, labels: str) -> Decimal | None:
    pattern = re.compile(
        rf"\b(?:{labels})\b\s*(?:is|are|of|equals|:|=)?\s*"
        rf"(?:(?:INR|Rs\.?|₹|USD|\$|EUR|€|GBP|£)\s*)?{_AMOUNT}(?!\d|,\d)",
        re.I,
    )
    match = pattern.search(message)
    if not match:
        return None
    amount = Decimal(match.group(1).replace(",", ""))
    magnitude = (match.group(2) or "").lower()
    multiplier = (
        Decimal("1000") if magnitude in {"k", "thousand", "thousands"} else
        Decimal("1000000") if magnitude in {"m", "million", "millions"} else
        Decimal("100000") if magnitude in {"lakh", "lakhs"} else
        Decimal("10000000") if magnitude in {"crore", "crores"} else
        Decimal("1")
    )
    return amount * multiplier


def _currency_codes(message: str) -> set[str]:
    """Return normalized explicit currency markers present in an arithmetic request."""
    markers = re.findall(r"\b(?:INR|USD|EUR|GBP|Rs\.?)\b|[₹$€£]", message, re.I)
    aliases = {
        "INR": "INR", "RS": "INR", "RS.": "INR", "₹": "INR",
        "USD": "USD", "$": "USD",
        "EUR": "EUR", "€": "EUR",
        "GBP": "GBP", "£": "GBP",
    }
    return {aliases.get(marker.upper(), aliases.get(marker, marker.upper())) for marker in markers}


def _extract_balance_remainder(message: str) -> tuple[Decimal, Decimal, dict[str, Decimal]] | None:
    """Calculate explicitly itemized income-minus-expenses questions without an LLM."""
    if not re.search(r"\b(remain(?:s|ing)?|left|surplus)\b", message, re.I):
        return None

    # Subtraction across currencies is undefined without an exchange-rate conversion.
    if len(_currency_codes(message)) > 1:
        return None

    income = _parse_labeled_amount(message, r"(?:monthly\s+)?(?:income|salary)")
    if income is None:
        return None

    expense_labels = {
        "rent": r"rent",
        "EMI": r"emi",
        "groceries": r"groceries?",
        "utilities": r"utilities?",
        "food": r"food",
        "insurance": r"insurance",
        "loan payment": r"loan payments?",
        "subscriptions": r"subscriptions?",
        "transport": r"transport(?:ation)?",
    }
    expenses: dict[str, Decimal] = {}
    for label, pattern in expense_labels.items():
        amount = _parse_labeled_amount(message, pattern)
        if amount is not None:
            expenses[label] = amount

    # Do not silently ignore an amount just because its label is outside the
    # supported expense vocabulary (for example, a credit-card bill). Require each
    # numeric amount in the request to map to income or one supported expense.
    # This deliberately falls back on more ambiguous requests rather than reporting
    # an overstated remainder. Unrelated numerals (such as a time horizon) can also
    # trigger the fallback, which is safer than guessing.
    amount_mentions = list(
        re.finditer(rf"(?<![A-Za-z0-9,.]){_AMOUNT}(?!\d|,\d)", message, re.I)
    )
    if len(amount_mentions) > 1 + len(expenses):
        return None
    if not expenses:
        return None
    spent = sum(expenses.values(), Decimal("0"))
    return income - spent, income, expenses
