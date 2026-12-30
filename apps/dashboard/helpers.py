import re

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import render

from apps.catalog.models import ProductVariant, Review
from apps.contact.models import ContactMessage
from apps.orders.models import Order
from apps.payments.models import MpesaTransaction


def low_stock_variants():
    return ProductVariant.objects.filter(
        product__track_inventory=True, product__is_active=True, stock__lte=settings.LOW_STOCK_THRESHOLD
    ).select_related("product")


def nav_counts() -> dict:
    """Numbers shown as red badges in the menu. Cheap queries only."""
    return {
        "new_orders": Order.objects.filter(status=Order.Status.PENDING).count(),
        "new_messages": ContactMessage.objects.filter(status=ContactMessage.Status.NEW).count(),
        "pending_reviews": Review.objects.filter(is_approved=False).count(),
        "payment_checks": MpesaTransaction.objects.filter(needs_review=True).count(),
        "low_stock": low_stock_variants().values("product_id").distinct().count(),
    }


def page(request, template, **context):
    """render() plus the menu badges, so every page shows the same counts."""
    return render(request, template, {"counts": nav_counts(), **context})


def paginate(request, queryset, per_page=20):
    paginator = Paginator(queryset, per_page)
    return paginator.get_page(request.GET.get("page"))


def order_search(qs, q: str):
    q = (q or "").strip()
    if not q:
        return qs
    match = Q(reference__icontains=q) | Q(customer_name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q)
    # Phones are stored as +2547..., but people type 07... : match both spellings.
    digits = re.sub(r"\D", "", q)
    if len(digits) >= 4:
        match |= Q(phone__contains=digits)
        if digits.startswith("0"):
            match |= Q(phone__contains="254" + digits[1:])
    return qs.filter(match)


ORDER_TABS = [
    ("new", "New", [Order.Status.PENDING]),
    ("active", "In progress", [Order.Status.CONFIRMED, Order.Status.PROCESSING, Order.Status.READY]),
    ("done", "Done", [Order.Status.COMPLETED]),
    ("cancelled", "Cancelled", [Order.Status.CANCELLED]),
    ("all", "All", None),
]


def order_tab_counts() -> dict:
    agg = Order.objects.aggregate(
        **{key: Count("id", filter=Q(status__in=statuses)) for key, _, statuses in ORDER_TABS if statuses},
        all=Count("id"),
    )
    return agg
