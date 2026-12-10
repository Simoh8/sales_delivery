"""Delivery Note > Connections: add the delivery records.

Hooked through override_doctype_dashboards; the Delivery Note itself is not
changed. Both Delivery Job and Proof of Delivery link back through their
`delivery_note` field, which is the dashboard's standard fieldname.
"""


def get_data(data):
    data = dict(data or {})
    transactions = list(data.get("transactions") or [])
    if not any("Proof of Delivery" in (t.get("items") or []) for t in transactions):
        transactions.append({"label": "Delivery", "items": ["Delivery Job", "Proof of Delivery"]})
    data["transactions"] = transactions
    return data
