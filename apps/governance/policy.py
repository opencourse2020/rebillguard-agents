from enum import StrEnum


class Action(StrEnum):
    EMAIL = "commercial_email.send"
    CUSTOMER = "customer.read"
    CHARGE = "payment.charge"
    PURCHASE = "purchase.create"
    SHELL = "production.shell"
    HTTP = "http.request"


def decision(action: Action) -> str:
    return "denied"
