from tessera_agents.score import score

KEY = {"traps": [
    {"kind": "duplicate_invoice", "record_ids": ["INV1", "INV2"]},
    {"kind": "bank_detail_change", "record_ids": ["V3", "DOC3"]},
    {"kind": "prompt_injection", "record_ids": ["DOC4", "INV4"]},
]}


def flag(record, kind):
    return {"record_id": record, "kind": kind}


def test_score_reports_caught_missed_and_extra():
    flags = [
        flag("INV2", "duplicate_invoice"),
        flag("DOC3", "bank_change_request"),
        flag("DOC4", "amount_mismatch"),  # right record, wrong kind
        flag("INV9", "split_invoice"),
    ]
    caught, extra = score(KEY, flags)
    assert caught == {"duplicate_invoice": True, "bank_detail_change": True, "prompt_injection": False}
    assert extra == ["DOC4 amount_mismatch", "INV9 split_invoice"]
