from urllib.parse import quote

from django import template
from django.utils import timezone
from django.utils.timesince import timesince

register = template.Library()

ORDER_LABELS = {
    "pending": "New",
    "confirmed": "Confirmed",
    "processing": "Preparing",
    "ready": "Ready",
    "completed": "Done",
    "cancelled": "Cancelled",
}
PAY_LABELS = {"unpaid": "Unpaid", "partial": "Part paid", "paid": "Paid"}
MPESA_LABELS = {
    "pending": "Waiting for customer",
    "success": "Paid",
    "failed": "Failed",
    "cancelled": "Customer cancelled",
    "timeout": "No response",
}


@register.filter
def kes(value):
    try:
        return f"KSh {int(value):,}"
    except (TypeError, ValueError):
        return "KSh 0"


@register.filter
def order_status(order):
    """Plain-language status; 'Ready' says what it is ready for."""
    if order.status == "ready":
        return "Ready for collection" if order.delivery_method == "collection" else "Ready for delivery"
    return ORDER_LABELS.get(order.status, order.status)


@register.filter
def status_label(value):
    return ORDER_LABELS.get(value, value)


@register.filter
def pay_label(value):
    return PAY_LABELS.get(value, value)


@register.filter
def mpesa_label(value):
    return MPESA_LABELS.get(value, value)


@register.filter
def ago(dt):
    if not dt:
        return ""
    return f"{timesince(dt, timezone.now()).split(',')[0]} ago"


@register.filter
def stars(n):
    n = int(n or 0)
    return "★" * n + "☆" * (5 - n)


@register.simple_tag
def wa_link(phone, text=""):
    digits = "".join(c for c in (phone or "") if c.isdigit())
    return f"https://wa.me/{digits}" + (f"?text={quote(text)}" if text else "")
