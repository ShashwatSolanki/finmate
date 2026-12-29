"""Synthetic conversation families and constrained selection tasks for the local API."""

import ast
from itertools import product

from corpus import ROOT, SYSTEM, answer, compact, record


def runtime_text(file, prefix):
    tree = ast.parse((ROOT / "backend/app" / file).read_text(encoding="utf8"))
    return next(
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith(prefix)
    )


ONE = runtime_text("ml/finmate.py", "Choose one read-only")
MANY = runtime_text("agents/account_tools.py", "Select relevant financial")
COACH = SYSTEM + runtime_text("agents/budget_planner.py", "\nUse [AGENT: BUDGET]")
EXPLAIN = COACH + runtime_text("agents/budget_planner.py", " The app will show the figures.")
TOOLS = ("goals", "bills", "limits", "worth")


def dialogues():
    def chat(agent, family, prompt, first, followup, final, lang, action, tools=()):
        return record(
            agent,
            family,
            [(prompt, answer(agent, first, action, tools)), (followup, answer(agent, final, action, tools))],
            lang=lang,
        )

    for i in range(180):
        a, b = 285 + i * 13, 145 + i * 7
        hi = i % 2 == 1
        lang = "hi-en" if hi else "en"
        cat, hindi = [
            ("fuel", "petrol"),
            ("food", "khane"),
            ("rent", "kiraye"),
            ("travel", "safar"),
            ("shopping", "shopping"),
            ("groceries", "rashan"),
            ("medicine", "dawai"),
        ][i % 7]
        prior, current = [("last week", "this week"), ("last month", "this month"), ("yesterday", "today")][
            i % 3
        ]
        then, now = [("pichhle hafte", "is hafte"), ("pichhle mahine", "is mahine"), ("kal", "aaj")][i % 3]
        context = f"[Recorded data]\n{cat.title()} {current} INR {a}, {prior} INR {b}. Other expenses {prior} INR {a+40}."
        question = (
            f"{now.capitalize()} {hindi} pe kitna kharch hua?"
            if hi
            else f"What did I spend on {cat} {current}?"
        )
        follow = f"Aur {then}?" if hi else f"What about {prior}?"
        first = f"Your recorded {cat} expenses total INR {a} {current}. Other categories are excluded."
        last = f"You spent INR {b} on {cat} {prior}. That is INR {a-b} less than {current}."
        period = chat(
            "BUDGET",
            "period",
            context + "\n" + question,
            first,
            follow,
            last,
            lang,
            "Use the same category for the requested period",
            ["list_transactions"],
        )
        yield period
        if i % 3 == 0:
            # The production coaching prompt embeds dialogue as history in the user turn.
            prompt = (
                context
                + f"\n[Background]\nUser: {question}\nAssistant: {first}\n\n[Current question]\n{follow}"
            )
            yield record(
                "BUDGET",
                "history",
                [(prompt, answer("BUDGET", last, "Compare the two recorded periods"))],
                lang=lang,
                system=COACH,
                group=period["group"],
            )

        amount = 700 + i * 21
        question = "Isko bhi add kar doon?" if hi else "Should I add this one too?"
        yield chat(
            "BUDGET",
            "receipt",
            f"[Recorded data] Saved UPI debit of INR {amount} at Lotus Cafe today. Uploaded cafe receipt for INR {amount}, also today.\n{question}",
            "The amount, merchant and date match a saved debit. Is the receipt for that same payment?",
            "Haan, wahi payment hai." if hi else "Yes, it's the same payment.",
            f"Keep the existing INR {amount} debit. Adding the receipt as a second expense would count that purchase twice.",
            lang,
            "Check for a matching debit",
            ["list_transactions"],
        )

        code = ["EUR", "USD", "GBP"][i % 3]
        yield chat(
            "BUDGET",
            "currency",
            f"[Recorded data] {cat.title()} INR {a}, {code} {i+9}. No exchange rate.\n"
            + ("Total kitna hua?" if hi else "Can you total this?"),
            f"The recorded totals are INR {a} and {code} {i+9}. I need an exchange rate to combine them.",
            "Sirf rupees mein jo entries hain?" if hi else "Just the original rupee entries, please.",
            f"Your INR entries total INR {a}. I excluded the {code} payment.",
            lang,
            "Keep currencies separate",
        )

        invoice_no = f"FM-{7100+i}"
        qty, price = 2 + i % 6, 435 + i * 5
        base = qty * price
        gst = ("5", "12", "18")[i % 3]
        tax = base * int(gst) / 100
        item = ["lamps", "keyboards", "chairs", "bottles", "stands", "cables", "mugs"][i % 7]
        yield chat(
            "INVOICE",
            "gst",
            f"Invoice {invoice_no}, {qty} {item} at INR {price} each. "
            + ("Pehle subtotal batao." if hi else "Show the subtotal first."),
            f"The subtotal for {qty} {item} is INR {base:,.2f}. No tax has been added.",
            f"Ab {gst}% GST lagao." if hi else f"Add GST at {gst}% on top.",
            f"GST at {gst}% adds INR {tax:,.2f}. The revised invoice total is INR {base+tax:,.2f}.",
            lang,
            "Calculate tax on the subtotal once",
            ["invoice_generator"],
        )

        yield chat(
            "INVOICE",
            "invoice_edit",
            f"Draft FM-{8500+i} for INR {a} in repairs and INR {b} for parts. Net 15.",
            f"The draft totals INR {a+b:,.2f} for repairs and parts. Payment terms are Net 15.",
            "Parts hata do, baaki same." if hi else "Remove the parts line and leave everything else alone.",
            f"The revised draft includes repairs of INR {a:,.2f} only. It keeps the Net 15 terms.",
            lang,
            "Review the revised draft",
            ["invoice_generator"],
        )

        months = i % 11 + 2
        yield chat(
            "INVESTMENT",
            "sip",
            f"My SIP is INR {a} a month. " + ("Kitna milega?" if hi else "What will I have at the end?"),
            "How many months will you contribute? I can total your deposits separately from uncertain investment returns.",
            f"{months} mahine. Sirf deposits." if hi else f"{months} months, just what I put in.",
            f"At INR {a} a month for {months} months, your contributions total INR {a*months:,.2f}. Actual market value can differ.",
            lang,
            "Separate contributions from returns",
        )

        yield chat(
            "INVESTMENT",
            "missing_quote",
            f"I hold {i+2} units at INR {a} each. No live quote is available. "
            + ("Abhi profit kitna hai?" if hi else "Can you tell me my current gain?"),
            "I need a current price to calculate the gain. What price per unit should I use?",
            f"INR {a+8} per unit.",
            f"At that price your unrealized gain is INR {8*(i+2):,.2f} before fees and taxes. This uses the price you supplied.",
            lang,
            "Compare supplied price with average cost",
        )

        pay, spent, planned = 22000 + 137 * i, 14200 + 64 * i, 1600 + 13 * i
        goal = ("travel", "education", "a deposit", "moving", "an emergency fund")[i % 5]
        user = f"[Recorded data]\nMonthly income INR {pay}, expenses INR {spent}, contribution to {goal} INR {planned}. Verified remainder INR {pay-spent-planned}.\n\n[Current question]\n"
        user += "Is goal ke liye aur kaise bachaun?" if hi else "How can I save more for this goal?"
        advice = [
            "Check what is still due before payday. Move only the uncommitted balance to your savings goal.",
            "List unpaid essentials before increasing the transfer. That helps avoid pulling money back from savings mid-month.",
            "Check that the savings transfer was not already counted as spending. If it was, correct that entry before deciding on another deposit.",
            "Review your next bills alongside the planned contribution. Keep enough available to cover both before increasing the transfer.",
        ][i % 4]
        yield record(
            "BUDGET",
            "goal_coaching",
            [(user, answer("BUDGET", advice, "Check upcoming commitments"))],
            lang=lang,
            system=EXPLAIN,
        )

    for text, reply in [
        ("Increase it?", "Which amount would you like to change? Tell me the current amount and your aim."),
        (
            "Is that a lot?",
            "Which purchase or total are you asking about? A category and period would help me compare it.",
        ),
        ("Can I do both?", "Which two goals are you considering? What amount and deadline does each have?"),
        ("Aur uska kya?", "Which item do you mean? A category or payment name would help."),
        (
            "Mera EMI badha doon?",
            "Do you mean a higher loan payment or a shorter loan term? What amount can you afford after essentials?",
        ),
        (
            "Should I cut it in half?",
            "Which expense or contribution do you mean? What do you need to free up each month?",
        ),
        (
            "Last time wala dikhao.",
            "Which previous item should I look up? Can you share a date or a category?",
        ),
        (
            "Make it cheaper.",
            "Which cost would you like to reduce? Is there anything you want to keep unchanged?",
        ),
        (
            "How much can I transfer?",
            "What is your available balance and what bills are still due? I need both to estimate a transfer.",
        ),
        (
            "Split it up for me.",
            "What total should I split? Do you want equal shares or a category breakdown?",
        ),
    ]:
        yield record(
            "BUDGET",
            "clarify",
            [(text, answer("BUDGET", reply, "Ask for the missing context"))],
            lang="hi-en" if any(t in text for t in ("Aur", "Mera", "wala")) else "en",
        )


def selectors():
    names = {
        "goals": ("savings goals", "progress toward my targets", "goal contributions", "bachat ke goals"),
        "bills": ("upcoming bills", "EMIs due soon", "recurring payments", "agle mahine ke bills"),
        "limits": ("category limits", "budget usage", "spending caps", "budget ki limits"),
        "worth": ("net worth", "assets minus debts", "assets and liabilities", "meri net worth"),
        "none": ("options", "progress", "next steps", "agli cheez"),
    }
    for tool, phrases in names.items():
        for i, (prefix, label) in enumerate(
            product(("Show my", "Can you check my", "Review my", "What about my"), phrases)
        ):
            hi = i % 4 == 3
            text = (
                f"{label.capitalize()} " + ("dikhao", "check karo", "batao", "kya hain")[i // 4] + "?"
                if hi
                else f"{prefix} {label}?"
            )
            yield record("TOOLS", "select_one", [(text, tool)], lang="hi-en" if hi else "en", system=ONE)
    for mask in range(16):
        selected = [k for index, k in enumerate(TOOLS) if mask & (1 << index)]
        for i in range(12):
            hi = i % 4 == 3
            terms = (" aur " if hi else " and ").join(names[k][i % 4] for k in selected)
            if hi:
                q = f"{terms} dekh kar batao." if terms else "Kharch kam kaise karun?"
            else:
                q = f"Help me plan around my {terms}." if terms else "Help me review everyday spending."
            history = ("I get paid monthly.", "My income varies.", "I want to plan for next month.")[i // 4]
            if not selected:
                q = [q, "How do I reduce delivery fees?", "How do I review food expenses?", q][i % 4]
            prompt = f"Context:\n{history}\nCurrent question:\n{q}"
            yield record(
                "TOOLS",
                "select_many",
                [(prompt, compact(selected))],
                lang="hi-en" if hi else "en",
                system=MANY,
                group="selection:" + q,
            )
