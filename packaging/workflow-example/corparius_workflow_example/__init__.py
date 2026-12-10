"""Example package demonstrating the public workflow SDK."""

from corparius.sdk import Module


def summarise(values):
    total = values["total_cents"]
    if total < 0:
        raise ValueError("The amount must be positive or zero")
    return {"invoice_summary": {"total_cents": total, "currency": "EUR"}}


invoice = Module(
    "invoice-review-example",
    1,
    (("total_cents", "integer"),),
    (("invoice_summary", "object"),),
    summarise,
)


def register(api):
    api.register_workflow(invoice.workflow(approval=True))
