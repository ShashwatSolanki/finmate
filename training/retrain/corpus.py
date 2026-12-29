"""Turn the original synthetic scenarios into grounded FinMate conversations."""

import ast
import hashlib
import json
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "training/data"
INTENTS = {"BUDGET": "budget_plan", "INVESTMENT": "investment_analysis", "INVOICE": "generate_invoice"}


def literal(path, name):
    """Use the runtime prompts without importing the application or its settings."""
    module = ast.parse((ROOT / path).read_text(encoding="utf8"))
    return next(
        ast.literal_eval(node.value)
        for node in module.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name
    )


SYSTEM = literal("backend/app/ml/finmate.py", "SYSTEM")


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


def normalize(text):
    return re.sub(r"[^\w₹$%]+", " ", text.casefold()).strip()


def money(raw):
    return Decimal(raw).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def answer(agent, prose, action, tools=()):
    tail = {"intent": INTENTS[agent], "steps": [action], "tools_needed": list(tools), "notes": ""}
    return f"[AGENT: {agent}]\n\n{prose}\n\n" + json.dumps(tail, ensure_ascii=False, separators=(",", ":"))


def record(agent, family, turns, *, group=None, lang="en", system=SYSTEM):
    messages = [{"role": "system", "content": system}]
    for user, response in turns:
        messages.extend([{"role": "user", "content": user}, {"role": "assistant", "content": response}])
    return dict(
        agent=agent, family=family, lang=lang, messages=messages, group=group or key(normalize(turns[0][0]))
    )


def tracker(text, _variant):
    if text.startswith("A very large"):
        rent, income = map(money, re.search(r"housing \(about ([\d.]+) vs income ([\d.]+)\)", text).groups())
        if rent >= income:
            msg = f"Housing alone consumes your income of {income:,.2f}. Check the billing period and whether anyone shares the cost before planning a savings transfer."
        else:
            msg = f"After housing, {income-rent:,.2f} remains before your other bills. List essential costs due before payday to see whether any amount is available to save."
        return "housing", text, msg, "Check housing costs and upcoming bills"
    if text.startswith("I track"):
        cat, income, spend = re.search(
            r"bucket is (.+?)\. Monthly income is about ([\d.]+), expenses about ([\d.]+)\.", text
        ).groups()
        question = f"My largest category is {cat}. Income was about {income} and expenses were {spend} this month. What should I prioritise?"
    else:
        spend, income, cat = re.search(
            r"expenses ([\d.]+) versus income ([\d.]+)\. Main category label is (.+?)\.", text
        ).groups()
        question = text
    gap = money(income) - money(spend)
    if gap < 0:
        start = f"Your expenses exceed income by about {abs(gap):,.2f}."
    elif not gap:
        start = "Your reported income and expenses are equal."
    else:
        start = f"Your figures leave roughly {gap:,.2f} before any missing bills."
    tip = {
        "Investments": "Separate investment transfers from purchases before deciding how much you can spend.",
        "Entertainment": "Check the renewal dates on entertainment subscriptions and flag any you no longer use.",
        "Dining Out": "Compare the cost of a typical restaurant meal with a home meal before choosing a weekly dining limit.",
        "Healthcare": "Keep necessary care in the budget and check whether any reimbursements are missing.",
        "Rent": "Protect the next rent payment and review flexible purchases separately.",
        "Groceries": "Start with duplicate grocery purchases and food waste while preserving regular meals.",
        "Transportation": "Compare the full cost of a travel pass with your actual commute fares.",
        "Insurance": "Check whether an annual premium made this month look unusually expensive before changing coverage.",
        "Utilities": "Compare usage and billing periods with the previous bill before setting a utilities target.",
        "Education": "Check whether a term fee is a one-off expense before changing your monthly plan.",
    }[cat]
    return "tracker", question, f"{start} {tip}", f"Review {cat} entries"


def household(text, variant):
    income = money(re.search(r"[Ii]ncome: ([\d.]+)\. Largest", text)[1])
    remaining = money(re.search(r"Disposable(?: income left)?: ([-\d.]+)\. ", text)[1])
    groceries = int(re.search(r"Groceries=(\d+)", text)[1])
    if text.startswith("Supporting"):
        count = int(text.split()[1])
        question = [
            f"I support {count} dependents. My monthly income is INR {income:,.2f}. I spend INR {groceries:,} on groceries and have INR {remaining:,.2f} left. How should I plan savings?",
            f"With {count} people depending on me, how can I save without cutting family essentials? Income INR {income:,.2f}, groceries INR {groceries:,}, monthly balance INR {remaining:,.2f}.",
            f"Monthly figures in INR: income {income:,.2f}, groceries {groceries:,}, balance {remaining:,.2f}. What should I check before putting money aside for my {count} dependents?",
        ][variant % 3]
        starts = [
            f"You report INR {remaining:,.2f} left after expenses.",
            f"Treat INR {remaining:,.2f} as an upper limit until you account for irregular bills.",
            f"Start with the INR {remaining:,.2f} balance, then check which costs are still due.",
        ]
        actions = [
            "Check upcoming school and medical costs before committing the remaining balance to savings.",
            "Reserve enough for the next grocery shop and unpaid bills, then choose a transfer you could repeat in a tighter month.",
            "Look back over the last few months for irregular family costs and set aside a share for those first.",
            "Keep essential meals covered. If groceries vary, compare receipts for waste and duplicate purchases.",
            "List the dates of unpaid family expenses and reserve those amounts before moving anything to savings.",
            "Check whether the grocery total already includes the next shopping trip so you do not budget for it twice.",
            "Divide upcoming annual costs across the months until they fall due and reserve that share first.",
            "Compare this balance with a lower-income month before setting a recurring deposit.",
        ]
        family = "family"
        msg = starts[(variant // 3) % len(starts)] + " " + actions[variant % len(actions)]
    else:
        cat, value = re.search(r"Groceries=\d+, (\w+)=(\d+)", text).groups()
        rate = money(re.search(r"Target savings: ([\d.]+)%", text)[1])
        target = money(income * rate / 100)
        question = (
            f"My monthly income is INR {income:,.2f}. Groceries cost INR {groceries:,} and {cat.lower()} costs INR {int(value):,}. "
            f"My balance is INR {remaining:,.2f} and I want to save {rate}% of income. Where should I cut first?"
        )
        checks = {
            "Transport": "Compare necessary commuting costs with optional trips first.",
            "Utilities": "Check consumption and billing dates before treating a higher utility bill as avoidable.",
            "Education": "Separate required fees from optional purchases before changing the education budget.",
        }
        family = "savings_target"
        if remaining >= target:
            msg = (
                f"Your {rate}% target is INR {target:,.2f}. The stated balance covers it with INR {remaining-target:,.2f} left. "
                "Check unpaid bills before making cuts to essentials."
            )
        else:
            msg = (
                f"The {rate}% target is INR {target:,.2f}, leaving a gap of INR {target-remaining:,.2f}. "
                + checks[cat]
            )
    if remaining < 0:
        msg = (
            f"The reported deficit is INR {-remaining:,.2f}. Check for one-off charges and protect groceries and other essentials "
            "before committing to a savings transfer."
        )
    return family, question, msg, "Check unpaid expenses before scheduling savings"


def investment(text, variant):
    if text.startswith("Market snapshot"):
        day, index, opening, closing = re.search(
            r"snapshot ([\d-]+): (.+?) opened near ([\d.]+) and closed near ([\d.]+)\.", text
        ).groups()
        opening, closing = money(opening), money(closing)
        delta = closing - opening
        direction = "higher" if delta > 0 else "lower"
        user = (
            f"Practice market data for {day}: {index} opened at {opening:,.2f} and closed at {closing:,.2f}. "
            + [
                "How should I interpret this move?",
                "Does this tell me what happens next?",
                "Should I change my investment plan based on that session?",
                "How large was the move and what can I infer?",
            ][variant % 4]
        )
        start = (
            f"In this example, {index} closed {abs(delta):,.2f} points {direction} than it opened."
            if delta
            else f"In this example, {index} closed unchanged."
        )
        end = [
            "One session cannot establish a trend. Compare several periods before drawing a conclusion.",
            "This observation alone cannot predict the next session. Do you have a longer price history?",
            "Before changing a plan, compare the risk you can tolerate with the time until you need the money.",
            "A single open and close reveal neither the intraday swings nor the cause of the move.",
        ][variant % 4]
        return "market", user, start + " " + end, "Compare the supplied opening and closing levels"
    monthly, mode, years = re.search(
        r"about (.+?) per month using (.+?)\. Annual .*?years\): (.+?)\. I use", text
    ).groups()
    question = text.replace("finacial", "financial").replace(
        "Annual income (survey): 0.", "Annual income unspecified."
    )
    if monthly == "Nil" or years == "Nil":
        msg = "The survey leaves some planning details open. What monthly amount is available and when will you need the money?"
    elif int(years) <= 3:
        msg = f"Check whether you can access the money within {years} year(s) without a penalty. What loss, if any, could you absorb before that deadline?"
    elif "Stocks" in mode or "Crypto" in mode:
        msg = f"Before committing {monthly} per month, consider how a sharp loss would affect this goal. What portion of your existing investments is already exposed to this risk?"
    else:
        msg = f"Compare the fees, withdrawal terms and risk of your options over {years} years. Is the planned monthly amount of {monthly} affordable after essential costs?"
    return "survey", question, msg, "Confirm time horizon and available contributions"


def invoice(text, old, audit):
    question = text.replace(" work � ", " work, ")
    terms = None
    if " hours at " in question:
        client, service, hours, rate = re.fullmatch(
            r"Draft an invoice for (.+?) for (.+?) work, (\d+) hours at \$(\d+)/hr\.", question
        ).groups()
        total = money(hours) * int(rate)
        if total != money(re.search(r"total=\$([\d.]+)", old)[1]):
            audit["hourly_totals_corrected"] += 1
        line = f"{hours} hours of {service} at USD {rate} per hour comes to USD {total:,.2f}"
    else:
        if question.startswith("I need"):
            client, raw, service, terms = re.fullmatch(
                r"I need to invoice (.+?) \$([\d.]+) for (.+?)\. Payment terms (.+)\.", question
            ).groups()
        elif question.startswith("Create"):
            service, client, raw = re.fullmatch(
                r"Create a professional invoice for (.+?) delivered to (.+?), total \$([\d.]+)\.", question
            ).groups()
        else:
            client, service, raw = re.fullmatch(
                r"My client (.+?) owes me for (.+?)\. How do I invoice them for \$([\d.]+)\?", question
            ).groups()
        total = money(raw)
        line = f"{service} for USD {total:,.2f}"
    end = (
        f"The requested payment terms are {terms}."
        if terms
        else "What payment terms should appear on the invoice?"
    )
    return (
        "hourly" if " hours at " in question else "flat_fee",
        question,
        f"Draft for {client} — {line}. {end}",
        "Review invoice details before export",
    )


def clean(number, row, audit):
    system, user, assistant = row["messages"]
    if [x["role"] for x in (system, user, assistant)] != ["system", "user", "assistant"]:
        raise ValueError(f"Unexpected roles on row {number}")
    text, old = user["content"], assistant["content"]
    agent = re.match(r"\[AGENT: (\w+)\]", old)[1]
    if json.loads(old.splitlines()[-1])["intent"] != INTENTS[agent]:
        raise ValueError(f"Agent and intent differ on row {number}")
    audit["damaged_characters_repaired"] += text.count("�")
    variant = int(key(text)[:8], 16)
    if agent == "BUDGET":
        fn = household if "Groceries=" in text else tracker
        family, prompt, msg, action = fn(text, variant)
    elif agent == "INVESTMENT":
        family, prompt, msg, action = investment(text, variant)
    else:
        family, prompt, msg, action = invoice(text, old, audit)
    tools = ["invoice_generator"] if agent == "INVOICE" else []
    entry = record(agent, family, [(prompt, answer(agent, msg, action, tools))])
    entry["line"] = number
    return entry
