"""
Rule-based document check, used when no AI model is available (for example, quota used up).

It looks for common one-sided terms in Indian rental and sale documents. It is much less
thorough than the AI analysis, and results say so.
"""
import re
from typing import Any, Dict, List, Optional

# (pattern, risk level, problem, recommendation). Patterns are matched case-insensitively.
RULES = [
    (r"no upper limit|without (any )?(upper )?limit|uncapped", "high",
     "A penalty or charge has no upper limit.",
     "Cap late fees, for example at simple interest of 1-2% per month on the overdue amount."),
    (r"(\d+(\.\d+)?)\s*(percent|%) of the monthly rent for each day", "high",
     "The daily late penalty is very high.",
     "Allow a grace period and charge modest interest only on the overdue amount."),
    (r"(deduct|forfeit)[^.]*(considers fit|sole discretion|without (giving )?(bills|reasons|any reason))", "high",
     "Money can be kept without justification.",
     "Allow deductions only for unpaid dues or damage, with an itemised statement and bills."),
    (r"entire (security )?deposit is forfeited|forfeit(ed)? the entire", "high",
     "The whole deposit is lost for leaving early.",
     "Limit the charge for early exit to rent for the notice period."),
    (r"refund it within (6\d|[7-9]\d|\d{3}) days|within (6\d|[7-9]\d|\d{3}) days after", "caution",
     "The deposit refund period is long.",
     "Ask for the refund within 15-30 days of handing back possession."),
    (r"licensor is not bound|landlord is not bound|only the licensee", "high",
     "The obligation applies to only one side.",
     "Make lock-in, notice and costs apply equally to both parties."),
    (r"at any time without (giving )?(any )?reason", "high",
     "The other side can end the agreement at any time without reason.",
     "Require the same written notice period from both parties."),
    (r"(\d+) days' notice[^.]*\. the licensee must give (\d+) months", "high",
     "The notice periods are very unequal.",
     "Use the same notice period for both parties."),
    (r"sole discretion|at the licensor's discretion|as the licensor (decides|considers)", "caution",
     "One party decides alone.",
     "Replace discretion with fixed, written terms agreed by both parties."),
    (r"increase by (1[1-9]|[2-9]\d) percent|(1[1-9]|[2-9]\d)\s*% (increase|escalation)", "caution",
     "The rent increase is higher than the common 5-10%.",
     "Negotiate an increase of 5-10% on renewal, fixed in the agreement."),
    (r"revise the rent during the term", "high",
     "Rent can be changed during the agreement.",
     "Fix the rent for the whole term."),
    (r"enter[^.]*(at any time|without (prior )?notice)|including at night", "high",
     "The owner can enter without notice.",
     "Allow entry at reasonable hours with at least 24 hours' notice, except emergencies."),
    (r"(structural|seepage)[^.]*(licensee|tenant|buyer)|existed before possession", "high",
     "The tenant pays for structural or pre-existing defects.",
     "The owner should pay for structural repairs and existing defects."),
    (r"disconnect (the )?(water|electricity)|change the locks", "high",
     "Essential services can be cut off or the tenant locked out.",
     "Remove this. Disputes over payment should go through notice and the courts."),
    (r"waives? the right to approach|shall be final and binding", "high",
     "The right to go to court is taken away.",
     "Allow either party to approach the competent court or authority."),
    (r"(stamp duty|registration charges)[^.]*(licensee|buyer|tenant) alone|paid by the (licensee|buyer)\b", "caution",
     "One party pays all registration costs.",
     "Share stamp duty and registration charges, or agree them in writing."),
    (r"as-is basis|gives no assurance|no compensation is payable", "high",
     "The seller gives no assurance of clear title or timely possession.",
     "Require a clear title warranty and a fixed possession date with compensation for delay."),
    (r"to be decided later", "high",
     "A key date is left open.",
     "Fix the date in the document."),
    (r"(dues|charges)[^.]*(before the sale|past)[^.]*paid by the buyer|all past", "caution",
     "Dues from before the sale are passed to the buyer.",
     "The seller should clear all dues up to the date of transfer."),
    (r"even of one day|by even one day", "caution",
     "A one-day delay has a severe consequence.",
     "Add a reasonable grace period."),
]

HEADING_RE = re.compile(r"^\s*(\d{1,2})\.\s+([A-Z][^\n]{1,80})$", re.MULTILINE)
AMOUNT = r"Rs\.?\s*(\d[\d,]*)"


def split_clauses(text: str) -> List[Dict[str, Any]]:
    """Split on numbered headings like '3. Lock-in Period'."""
    matches = list(HEADING_RE.finditer(text))
    clauses = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = " ".join(text[match.end():end].split())
        if body:
            clauses.append({"clause_number": int(match.group(1)), "heading": match.group(2).strip(), "text": body})
    return clauses


def _amount(pattern: str, text: str) -> Optional[int]:
    match = re.search(pattern + r"[^.]{0,60}?" + AMOUNT, text, re.IGNORECASE)
    return int(match.group(match.lastindex).replace(",", "")) if match else None


def _inr(amount: int) -> str:
    """Indian digit grouping: 270000 -> 2,70,000."""
    digits = str(amount)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])


def check_clause(clause: Dict[str, Any]) -> Dict[str, Any]:
    text = clause["text"]
    hits = [(level, problem, fix) for pattern, level, problem, fix in RULES if re.search(pattern, text, re.IGNORECASE)]
    if not hits:
        return {**clause, "risk_level": "standard",
                "meaning": "The basic check found no common risk patterns here. Read it yourself to confirm.",
                "problem": "", "recommendation": "", "law_reference": ""}
    level = "high" if any(h[0] == "high" for h in hits) else "caution"
    return {**clause, "risk_level": level,
            "meaning": "Flagged by the basic check.",
            "problem": " ".join(dict.fromkeys(h[1] for h in hits)),
            "recommendation": " ".join(dict.fromkeys(h[2] for h in hits)),
            "law_reference": ""}


def basic_check(text: str, doc_type: str = "rent_agreement") -> Dict[str, Any]:
    flat = " ".join(text.split())
    # Receipts and reports are not contracts: risk labels on them would be meaningless.
    is_contract = doc_type in ("rent_agreement", "sale_deed")
    clauses = [check_clause(c) for c in split_clauses(text)] if is_contract else []
    high = sum(c["risk_level"] == "high" for c in clauses)
    caution = sum(c["risk_level"] == "caution" for c in clauses)

    key_data = {
        "rent_amount": _amount(r"(monthly )?rent", flat),
        "deposit_amount": _amount(r"deposit", flat),
        "maintenance_amount": _amount(r"maintenance", flat),
    }
    lock_in = re.search(r"lock-in(?: period)?(?: is| of)?\s*(\d+)\s*months?", flat, re.IGNORECASE)
    key_data["lock_in_months"] = int(lock_in.group(1)) if lock_in else None

    terms = []
    if key_data["rent_amount"]:
        terms.append(f"rent Rs. {_inr(key_data['rent_amount'])}")
    if key_data["deposit_amount"]:
        terms.append(f"deposit Rs. {_inr(key_data['deposit_amount'])}")
    if key_data["lock_in_months"]:
        terms.append(f"lock-in {key_data['lock_in_months']} months")
    summary = "Basic check only (AI analysis was unavailable). "
    if terms:
        summary += "Key terms found: " + ", ".join(terms) + ". "
    if clauses:
        summary += f"{high} high-risk and {caution} caution clause(s) flagged out of {len(clauses)}. "
    elif is_contract:
        summary += "No numbered clauses were found to check. "
    summary += "Upload again later for a full AI analysis."
    return {"summary": summary, "clauses": clauses, "key_data": {k: v for k, v in key_data.items() if v}}


def search_documents(question: str, documents: list) -> str:
    """Return the passages that best match the question's words."""
    stop = {"what", "is", "the", "my", "a", "an", "of", "in", "and", "or", "for", "to", "do", "does", "how",
            "much", "which", "are", "if", "i", "me", "about", "tell", "there", "any", "on", "be", "it"}
    words = {w for w in re.findall(r"[a-z0-9-]+", question.lower()) if w not in stop and len(w) > 2}
    scored = []
    for doc in documents:
        text = doc.extracted_text or ""
        for clause in split_clauses(text) or [{"heading": doc.filename, "text": " ".join(text.split())[:600]}]:
            haystack = f"{clause['heading']} {clause['text']}".lower()
            score = sum(haystack.count(w) for w in words)
            if score:
                scored.append((score, doc.filename, clause))
    if not scored:
        return "AI answers are unavailable right now, and no passage in your documents matched those words."
    scored.sort(key=lambda s: -s[0])
    lines = ["AI answers are unavailable right now. These passages from your documents match your question:"]
    for _, filename, clause in scored[:3]:
        lines.append(f"\n{filename} — {clause['heading']}:\n{clause['text']}")
    return "\n".join(lines)
