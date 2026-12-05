
from __future__ import annotations
from pathlib import Path
import json
from difflib import SequenceMatcher
from functools import lru_cache
from .common import norm_ref, norm_name, date_distance, parse_date
from db.database import get_conn, init_db
from db.repository import (
    list_records, create_case, create_link, create_exception,
    audit, clear_reconciliation_results
)

ROOT=Path(__file__).resolve().parents[1]
DEFAULT_MERCHANT="merchant_demo"

@lru_cache(maxsize=65536)
def _sim_norm(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()

def sim(a,b):
    return _sim_norm(norm_name(a), norm_name(b))

def _prepare_payments(payments):
    prepared = []
    for p in payments:
        prepared.append({
            "raw": p,
            "record_id": p["record_id"],
            "amount": int(p["amount"] or 0),
            "ref": norm_ref(p["reference"]),
            "name": norm_name(p["customer_name"]),
            "date": parse_date(p["event_date"]),
        })
    return prepared

def reconcile_one(invoice,payments,used,prepared_payments=None,ref_index=None):
    if prepared_payments is None:
        prepared_payments = _prepare_payments(payments)
    if not prepared_payments:
        return "UNRESOLVED",0,None,"No payment candidates."

    ia = int(invoice["amount"] or 0)
    ia_denom = ia if ia > 0 else 1
    inv_ref = norm_ref(invoice["reference"])
    inv_name = norm_name(invoice["customer_name"])
    inv_date = parse_date(invoice["event_date"])

    best = None   # (score, idx, p_raw, exact, amount_ratio, ns, dd)
    second = None
    seen = set()

    def eval_payment(idx, pp):
        nonlocal best, second
        pa = pp["amount"]
        amount_ratio = max(0.0, 1.0 - abs(ia - pa) / ia_denom)
        pay_ref = pp["ref"]
        exact = bool(inv_ref) and inv_ref == pay_ref
        partial = bool(inv_ref and pay_ref and inv_ref in pay_ref)
        if inv_date is not None and pp["date"] is not None:
            dd = abs((inv_date - pp["date"]).days)
        else:
            dd = 999
        ds = 1.0 if dd <= 7 else (0.8 if dd <= 15 else (0.5 if dd <= 45 else 0.0))
        ref_score = 1.0 if exact else (0.7 if partial else 0.0)
        base_score = 0.45 * ref_score + 0.30 * amount_ratio + 0.10 * ds

        # Upper-bound prune: if even a 1.0 name similarity cannot beat second-best,
        # skip SequenceMatcher completely (mathematically identical top-2).
        if second is not None and (base_score + 0.15) < second[0]:
            return

        ns = _sim_norm(inv_name, pp["name"])
        score = base_score + 0.15 * ns
        cand = (score, idx, pp["raw"], exact, amount_ratio, ns, dd)

        if best is None or score > best[0]:
            second = best
            best = cand
        elif second is None or score > second[0]:
            second = cand

    # Evaluate exact-reference matches first so top-2 bounds tighten immediately.
    if ref_index is not None and inv_ref:
        for idx in ref_index.get(inv_ref, ()):
            seen.add(idx)
            eval_payment(idx, prepared_payments[idx])

    for idx, pp in enumerate(prepared_payments):
        if idx in seen:
            continue
        eval_payment(idx, pp)

    if best is None:
        return "UNRESOLVED",0,None,"No payment candidates."

    score, _, p, exact, amount_ratio, ns, dd = best
    margin = score - (second[0] if second else 0)

    if p["record_id"] in used:
        return "REVIEW",round(score,4),None,"Best candidate is already allocated to another invoice."
    if exact and amount_ratio>=.999:
        return "RECONCILED",.995,p,"Exact normalized invoice reference and exact amount."
    if score>=.88 and margin>=.12:
        return "RECONCILED",round(min(.97,score+.03),4),p,"High-confidence multi-signal relationship."
    if score>=.70:
        return "REVIEW",round(score,4),None,"Plausible candidate but evidence is insufficient for automatic close."
    return "UNRESOLVED",round(score,4),None,"Insufficient evidence to safely reconcile."

def run(merchant_id=DEFAULT_MERCHANT):
    # The API initializes the schema at startup. Avoid schema/WAL setup during
    # reconciliation, where another request may be writing.
    conn = get_conn()
    clear_reconciliation_results(merchant_id, conn=conn)
    invoices=list_records(merchant_id,"merchant","invoice")
    payments=list_records(merchant_id,"payment","payment")
    prepared_payments = _prepare_payments(payments)
    ref_index = {}
    for idx, pp in enumerate(prepared_payments):
        if pp["ref"]:
            ref_index.setdefault(pp["ref"], []).append(idx)

    used=set(); results=[]

    for inv in invoices:
        status,conf,selected,reason=reconcile_one(
            inv, payments, used, prepared_payments=prepared_payments, ref_index=ref_index
        )
        cid=create_case(
            merchant_id,"invoice_to_payment",status,conf,
            inv["record_id"],selected["record_id"] if selected else None,
            "db_reconciliation_v2",reason,conn=conn
        )
        if selected:
            used.add(selected["record_id"])
            create_link(cid,inv["record_id"],selected["record_id"],
                        "invoice_payment",conf,"db_reconciliation_v2",conn=conn)
        else:
            create_exception(cid,"HIGH" if status=="UNRESOLVED" else "MEDIUM",reason,conn=conn)
        audit(merchant_id,"RECONCILIATION_DECISION","system:reconciliation",{
            "invoice_record_id":inv["record_id"],
            "payment_record_id":selected["record_id"] if selected else None,
            "status":status,"confidence":conf
        },case_id=cid,conn=conn)
        results.append(status)

    conn.commit()
    conn.close()

    summary={
        "merchant_id":merchant_id,
        "invoice_cases":len(results),
        "reconciled":results.count("RECONCILED"),
        "review":results.count("REVIEW"),
        "unresolved":results.count("UNRESOLVED"),
        "auto_reconciled_rate":round(results.count("RECONCILED")/len(results),4) if results else 0
    }
    (ROOT/"outputs"/"db_reconciliation_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))
    return summary

if __name__=="__main__":
    init_db()
    run()
