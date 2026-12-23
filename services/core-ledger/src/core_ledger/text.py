import re


def digits(invoice_number: str) -> str:
    """The numeric core of an invoice number, ignoring punctuation and leading zeros."""
    return re.sub(r"\D", "", invoice_number).lstrip("0")
