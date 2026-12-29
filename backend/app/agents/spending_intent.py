"""Recognize spending queries, category names and coaching context."""
import re
from decimal import Decimal

from app.agents.finance_context import extract_monthly_income
from app.agents.periods import is_period
from app.agents.text_utils import strip_specialist_observations


_CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "food": (
        "food", "foods", "groceries", "grocery", "dining", "dining out", "eating out",
        "restaurant", "restaurants", "cafe", "cafes", "café", "cafés", "food & dining", "food delivery",
        "food and dining", "food & drink", "food and drink", "food & beverages", "food and beverages",
    ),
    "rent": ("rent", "housing"),
    "transport": ("transport", "transportation", "travel", "fuel", "commute"),
    "utilities": ("utilities", "utility", "electricity", "water", "internet"),
    "healthcare": ("healthcare", "health", "medical", "pharmacy"),
    "shopping": ("shopping", "clothing"),
    "entertainment": ("entertainment", "subscriptions", "subscription"),
}


def _original_user_request(message: str) -> str:
    """Remove Auto-mode observations before classifying intent or extracting amounts."""
    return strip_specialist_observations(message)


def _asks_for_transaction_total(message: str) -> bool:
    """Match a direct total-spending question, not any request that mentions expenses."""
    request = message.casefold()
    if re.search(r"\bhow much (?:can|could|should|may|will)\b", request):
        return False
    if re.search(r"\bwhat (?:did (?:i|we) spend|have (?:i|we) spent|was my (?:spending|spend))\b", request):
        return True
    terse = re.fullmatch(
        r"(?:(?:show|check|give me) )?(?:my )?(?:([a-z &-]{2,36}) )?(?:spending|expenses|spend)"
        r"(?: (?:in |for |over |during )?(?:the )?(.+))?", request.strip(" .?!"))
    if terse and (not terse[1] or any(terse[1] in group for group in _CATEGORY_ALIASES.values())):
        tail = terse[2] or ""
        if not tail or is_period(tail) or re.match(r"^(?:on|from|between|since) ", tail):
            return True
    return bool(
        re.search(
            r"\bhow much\b.{0,35}\b(?:spend|spent|spending|expenses?|transactions?)\b",
            request,
        )
        or re.search(
            r"\b(?:total|sum)\b.{0,35}\b(?:spend|spent|spending|expenses?)\b",
            request,
        )
        or re.search(
            r"\b(?:spend|spent|spending|expenses?)\b.{0,35}\b(?:total|sum)\b",
            request,
        )
    )


def _asks_for_spending_report(message: str) -> bool:
    """Detect financial report/audit intents and keep numeric work out of LLM fallback."""
    # "Compare budgeting methods" and "summarize the envelope method" are
    # education requests. Only compare/summarize records when they are the subject.
    if re.search(r"\b(?:methods?|strategies|rules?|techniques?|approaches|systems?|budgeting styles?)\b", message, re.I):
        if not re.search(
            r"\b(?:audit|recorded|actual|spent|transactions?|my spending|my expenses|by category|"
            r"totals?|duplicates?|previous month|last month|this month)\b", message, re.I
        ):
            return False
    return bool(
        re.search(
            r"\b(?:audit|auditing|summari[sz]e|summary|compare|comparison|month[- ]over[- ]month|"
            r"calendar month|previous month|month before|by category|category totals|recorded transactions|"
            r"recorded expenses|transaction history|expense summary|spending picture|transaction count|"
            r"count of transactions|number of transactions|date range|total expenses|expense totals|"
            r"spending totals|identify duplicates|duplicate-looking|duplicates)\b",
            message,
            re.I,
        )
        or (
            re.search(r"\b(?:transactions?|expenses?)\b", message, re.I)
            and re.search(r"\b(?:report|show|calculate|list)\b", message, re.I)
            and re.search(r"\b(?:total|totals|count|categories|date range)\b", message, re.I)
        )
    )


def _explicitly_requests_budget_plan(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:propose|create|set|suggest|design|recommend)\b.{0,35}\b(?:budget|budget caps?|allocation|split)\b",
            message,
            re.I,
        )
        or re.search(r"\b50\s*/\s*30\s*/\s*20\b|\bsplit into needs, wants, and savings\b", message, re.I)
    )


def _asks_for_investable_surplus(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:investable surplus|amount available to invest|money available for investing|"
            r"available for monthly investing|how much can i invest|how much money can i invest|"
            r"afford to invest|available to invest)\b",
            message,
            re.I,
        )
        or (
            re.search(r"\bhow much\b.{0,55}\b(?:available|surplus)\b", message, re.I)
            and re.search(r"\b(?:invest|investing|investment)\b", message, re.I)
        )
    )


def _asks_for_surplus_prerequisites(message: str) -> bool:
    """Detect requests asking what must be verified before a surplus estimate."""
    return bool(
        _asks_for_investable_surplus(message)
        and re.search(
            r"\b(?:before estimating|before calculating|what additional data|what information is required|"
            r"what data is required|additional data is required|missing inputs)\b",
            message,
            re.I,
        )
    )


def _contains_category_term(text: str, term: str) -> bool:
    return bool(re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text.casefold()))


_VARIABLE_INCOME = re.compile(
    r"\b(?:(?:irregular|variable|fluctuating|inconsistent|unpredictable) (?:income|salary|pay)|"
    r"(?:income|pay|salary|earnings) (?:var(?:y|ies)|fluctuates?|changes?|is (?:irregular|variable|inconsistent)))\b", re.I,
)


def _coaching_context(request: str, context: str | None) -> str:
    """Keep profile facts and relevant prior turns without replaying unrelated advice."""
    if not context:
        return ""
    before, _, retrieved = context.partition("[Retrieved memory]")
    profile, _, recent = before.partition("[Recent conversation]")
    if _VARIABLE_INCOME.search(request) or extract_monthly_income(request, None)[0] is not None:
        # A saved monthly figure is not a guaranteed baseline for variable pay.
        profile = re.sub(r"(?im)^.*(?:monthly income|salary).*$", "", profile)
    if re.search(r"\b(?:that|those|them|this|it|instead|above|earlier|previously|same|also)\b", request, re.I):
        selected = recent.strip()[-1400:]
    else:
        terms = set(re.findall(r"[a-z]{4,}", request.lower())) - {
            "have", "with", "much", "about", "could", "would", "from", "should", "what", "when",
            "month", "monthly", "budget", "spending", "help", "each", "more", "your", "into",
        }
        candidates = [*retrieved.splitlines(), *recent.splitlines()]
        relevant = [
            line for line in candidates if line.startswith("User: ")
            and terms.intersection(re.findall(r"[a-z]{4,}", line.lower()))
        ]
        selected = "\n".join(dict.fromkeys(relevant))[-1400:]
    return "\n".join(filter(None, (profile.strip()[:600], selected)))


def _requests_food_group(request: str) -> bool:
    return bool(re.search(r"\bfoods?\b", request, re.I)) and not any(
        _contains_category_term(request, alias)
        for alias in _CATEGORY_ALIASES["food"] if alias not in {"food", "foods"}
    )


def _requested_transaction_category(message: str, category_totals: dict[str, Decimal]) -> str | None:
    """Resolve one category even when it has no recent transactions.

    category_totals may include zero-valued historical category names. That lets
    the caller distinguish no activity in the reporting window from no such
    category in recent aggregates.
    """
    request = message.casefold()
    if not _asks_for_transaction_total(request):
        return None

    categories = [
        category.casefold()
        for category in category_totals
        if category.casefold() != "uncategorized"
    ]
    matched_groups: list[tuple[str, tuple[str, ...]]] = []
    for canonical, aliases in _CATEGORY_ALIASES.items():
        triggered = tuple(alias for alias in aliases if _contains_category_term(request, alias))
        if triggered:
            matched_groups.append((canonical, triggered))

    # Detect multiple requested domains before matching against stored categories.
    # Otherwise 'food and transport' could be reduced to 'food' when there are no
    # stored transport rows to match.
    if len(matched_groups) > 1:
        return None

    matches = [
        category
        for category in sorted(set(categories), key=len, reverse=True)
        if _contains_category_term(request, category)
    ]
    if matched_groups and matched_groups[0][0] == "food" and _requests_food_group(request):
        food_labels = set(categories).intersection(_CATEGORY_ALIASES["food"])
        if not matches or set(matches) <= food_labels:
            return next(iter(food_labels)) if len(food_labels) == 1 else "food"
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return None
    if len(matched_groups) != 1:
        return None

    canonical, _ = matched_groups[0]
    # Once the user's category intent is known, use the full synonym group to
    # match recorded category labels (e.g. 'food' should find 'Groceries').
    aliases = _CATEGORY_ALIASES[canonical]
    observed = [
        category
        for category in sorted(set(categories), key=len, reverse=True)
        if any(_contains_category_term(category, alias) for alias in aliases)
    ]
    if len(observed) == 1:
        return observed[0]
    if len(observed) > 1:
        return None
    # The category can be absent from all stored records. Return its intent so
    # the caller can report missing data instead of changing the subject.
    return canonical
