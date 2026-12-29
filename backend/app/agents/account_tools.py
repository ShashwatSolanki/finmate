"""Read-only personal finance tools. Identity and amounts always come from the server."""
import calendar
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from itertools import islice

from sqlalchemy import func, select

from app.agents.types import AgentName, AgentResult
from app.config import settings
from app.db.models import Budget, Plan, Transaction
from app.ml import finmate

INTENTS = {
    "goals": r"\b(?:my|show|list|track|check|progress on) (?:my )?(?:savings? )?goals?\b",
    "bills": r"\b(?:upcoming bills?|(?:my|list|show) (?:my )?(?:monthly |recurring )?bills|bills (?:are )?due)\b",
    "worth": r"\b(?:my|show|calculate|check) (?:my )?net worth\b",
    "limits": r"\b(?:budget progress|my (?:category )?(?:limits|budgets)|over budget|left in my .{0,36}budget)\b",
}
_LABELS = {"goals":"Savings goals", "bills":"Upcoming monthly bills", "limits":"Current category budgets",
           "worth":"Net worth from entered balances, excluding portfolio holdings"}


def _due(first, today):
    if first >= today:
        return first
    for offset in (0, 1):
        year, index = divmod(today.year*12+today.month-1+offset, 12)
        month = index+1
        candidate = date(year, month, min(first.day, calendar.monthrange(year, month)[1]))
        if candidate >= today:
            return candidate


def _facts(db, user_id, name, today):
    if name == "limits":
        for b in db.scalars(select(Budget).where(Budget.user_id == user_id,
                Budget.period_start <= today, Budget.period_end >= today).order_by(Budget.category)):
            if not b.currency:
                yield f"{b.category} — confirm the currency in Budgets & goals."
                continue
            value = db.scalar(select(func.sum(-Transaction.amount)).where(
                Transaction.user_id == user_id, Transaction.amount < 0, Transaction.currency == b.currency,
                func.lower(func.coalesce(func.nullif(func.trim(Transaction.category), ""), "Uncategorized")) == b.category.lower(),
                Transaction.occurred_on.between(b.period_start, b.period_end))) or Decimal(0)
            delta = b.limit_amount - value
            yield (f"{b.category} — {b.currency} {value:,.2f} recorded of {b.limit_amount:,.2f}, "
                   f"{abs(delta):,.2f} {'remaining' if delta >= 0 else 'over'} through {b.period_end}.")
        return
    kinds = {"worth": ["asset","liability"], "bills":["bill"], "goals":["goal"]}[name]
    plans = db.scalars(select(Plan).where(Plan.user_id == user_id, Plan.kind.in_(kinds)).order_by(Plan.name)).all()
    if name == "worth":
        totals = defaultdict(Decimal)
        for p in plans:
            totals[p.currency] += p.amount if p.kind == "asset" else -p.amount
        for code, total in sorted(totals.items()):
            yield f"{code} {total:,.2f}"
    if name == "goals":
        for p in plans:
            missing = max(Decimal(0), p.amount - p.saved)
            eta = ""
            if p.monthly > 0 and missing:
                months = (missing / p.monthly).to_integral_value(rounding="ROUND_CEILING")
                eta = f" About {months} month(s) at {p.monthly:,.2f} a month, excluding interest."
            yield f"{p.name} — {p.currency} {p.saved:,.2f} saved of {p.amount:,.2f}.{eta}"
    if name == "bills":
        for due, label, value, code in sorted((_due(p.due_date,today),p.name,p.amount,p.currency) for p in plans):
            yield f"{due} — {label}, {code} {value:,.2f}"


def account_answer(db, user_id, message):
    text = message.lower()
    if re.search(r"\b(?:how (?:do|can|should|could) i|advice|tips|help me|ways to|improve)\b", text):
        return None
    if re.search(r"\b(?:create|add|delete|update|change|edit|set|pay|generate|invoice|upload|last month|last year)\b", text):
        return None
    names = [key for key, pattern in INTENTS.items() if re.search(pattern, text)]
    selected = "rules"
    if not names:
        if not re.search(r"\b(?:what do i owe|my financial position|my saved plans|my progress|coming due|how am i tracking)\b", text):
            return None
        if settings.finmate_use_llm and finmate.llm_available():
            try:
                choice = finmate.generate(message[:600], selector=True, max_new_tokens=10).strip().lower()
                choice = re.sub(r" for (?:upcoming recurring payments|savings goal progress|category budget usage|assets minus debts)\.?$", "", choice)
                if choice in INTENTS:
                    names = [choice]
                    selected = "model"
            except Exception:
                pass
        if not names:
            return AgentResult(AgentName.BUDGET_PLANNER,
                "Do you mean your savings goals, budget limits, upcoming bills or net worth?",
                metadata={"source":"account_clarification"})
    paragraphs = []
    for name in names:
        lines = list(_facts(db, user_id, name, date.today()))
        paragraphs.append(_LABELS[name] + "\n" + ("\n".join(lines) if lines else
                          "No matching entries. Add one in Budgets & goals."))
    return AgentResult(AgentName.BUDGET_PLANNER, "\n\n".join(paragraphs), ["read_"+n for n in names],
                       {"source":"account_tools", "tools":", ".join(names), "selection":selected})


def plan_context(db, user_id):
    lines = []
    for name in ("goals","limits","bills"):
        lines.extend(islice(_facts(db, user_id, name, date.today()), 3))
    return "\n".join(lines)[:1000]


def check_amounts(prose, evidence):
    """Reject invented currency amounts even if the surrounding prose sounds plausible."""
    money = r"(?:₹|\$|€|£|\b(?:inr|usd|eur|gbp|rs\.?))\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:inr|usd|eur|gbp|rupees|dollars)\b"
    allowed = {Decimal(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", evidence)}
    for pair in re.findall(money, prose, re.I):
        if Decimal((pair[0] or pair[1]).replace(",", "")) not in allowed:
            raise ValueError("Unsupported amount")
