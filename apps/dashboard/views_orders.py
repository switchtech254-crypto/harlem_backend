from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.orders.models import InvalidTransition, Order, Payment
from apps.payments.services import PaymentError, initiate_mpesa_payment, reconcile_if_due
from apps.core.utils import normalize_phone
from django.core.exceptions import ValidationError

from .access import staff_required
from .forms import MpesaRequestForm, RecordPaymentForm
from .helpers import ORDER_TABS, order_search, order_tab_counts, page, paginate
from .templatetags.dash import order_status

S = Order.Status
ACTIONS = {"confirm": S.CONFIRMED, "prepare": S.PROCESSING, "ready": S.READY, "complete": S.COMPLETED, "cancel": S.CANCELLED}


def next_steps(order: Order) -> list[dict]:
    where = "collection" if order.delivery_method == "collection" else "delivery"
    done = "collected" if where == "collection" else "delivered"
    return {
        S.PENDING: [{"action": "confirm", "label": "✔ Confirm this order", "primary": True,
                     "hint": "Tells the customer you have their order and are working on it."}],
        S.CONFIRMED: [{"action": "prepare", "label": "Start preparing", "primary": True, "hint": "You are picking / printing / packing the items."},
                      {"action": "ready", "label": f"Skip ahead: ready for {where}", "primary": False, "hint": ""}],
        S.PROCESSING: [{"action": "ready", "label": f"Mark as ready for {where}", "primary": True, "hint": "The customer's tracking page will say it is ready."}],
        S.READY: [{"action": "complete", "label": f"Mark as {done}", "primary": True, "hint": "The customer has their items. This finishes the order."}],
    }.get(order.status, [])


@staff_required
def orders(request):
    q = request.GET.get("q", "").strip()
    tab = request.GET.get("tab", "new")
    if tab not in {t[0] for t in ORDER_TABS}:
        tab = "new"
    qs = Order.objects.prefetch_related("items")
    if q:
        qs, tab = order_search(qs, q), "all"
    else:
        statuses = next(s for k, _, s in ORDER_TABS if k == tab)
        if statuses:
            qs = qs.filter(status__in=statuses)
    counts = order_tab_counts()
    tabs = [{"key": k, "label": label, "count": counts.get(k, 0)} for k, label, _ in ORDER_TABS]
    return page(request, "dashboard/orders.html", tab=tab, tabs=tabs, q=q, rows=paginate(request, qs))


@staff_required
def order_detail(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related("items", "payments", "history__changed_by"), pk=pk)
    txns = list(order.mpesa_transactions.all()[:6])
    waiting = False
    for txn in txns:  # catches a missed M-Pesa callback while the page is open
        if txn.status == "pending":
            reconcile_if_due(txn)
            waiting = True
    if waiting:
        order = Order.objects.prefetch_related("items", "payments", "history__changed_by").get(pk=pk)
        txns = list(order.mpesa_transactions.all()[:6])
        waiting = any(t.status == "pending" for t in txns)
    cancel_warning = (
        f"Cancel order {order.reference}? The stock goes back on the shelf."
        + (f" The customer has already paid KSh {order.amount_paid:,}: remember to refund them." if order.amount_paid else "")
    )
    return page(
        request, "dashboard/order_detail.html",
        order=order, txns=txns, waiting_mpesa=waiting, steps=next_steps(order), cancel_warning=cancel_warning,
        can_cancel=order.status in (S.PENDING, S.CONFIRMED, S.PROCESSING, S.READY),
        pay_form=RecordPaymentForm(balance=order.balance_due, initial={"amount": order.balance_due, "method": "cash"}),
        mpesa_form=MpesaRequestForm(),
        mpesa_on=settings.MPESA_ENABLED,
    )


@staff_required
def order_print(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related("items"), pk=pk)
    return page(request, "dashboard/order_print.html", order=order)


@staff_required
@require_POST
def order_set_status(request, pk):
    order = get_object_or_404(Order, pk=pk)
    target = ACTIONS.get(request.POST.get("action", ""))
    if target is None:
        messages.error(request, "That action isn't available.")
    else:
        try:
            order.change_status(target, user=request.user, note="Changed in the shop panel")
            order.refresh_from_db()
            messages.success(request, f"Done. Order {order.reference} is now: {order_status(order)}.")
        except InvalidTransition as exc:
            messages.error(request, str(exc))
    return redirect("dashboard:order", pk=pk)


@staff_required
@require_POST
def order_record_payment(request, pk):
    order = get_object_or_404(Order, pk=pk)
    form = RecordPaymentForm(request.POST, balance=order.balance_due)
    if not form.is_valid():
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
        return redirect("dashboard:order", pk=pk)
    d = form.cleaned_data
    Payment.objects.create(order=order, method=d["method"], status=Payment.Status.CONFIRMED,
                           amount=d["amount"], reference=d.get("reference", ""))
    order.refresh_from_db()
    if order.payment_status == Order.PaymentStatus.PAID and order.status == S.PENDING:
        order.change_status(S.CONFIRMED, user=request.user, note="Paid in full, confirmed in the shop panel")
    messages.success(request, f"Recorded KSh {d['amount']:,}. " + ("The order is now fully paid." if order.balance_due == 0 else f"KSh {order.balance_due:,} is still owed."))
    return redirect("dashboard:order", pk=pk)


@staff_required
@require_POST
def order_request_mpesa(request, pk):
    order = get_object_or_404(Order, pk=pk)
    form = MpesaRequestForm(request.POST)
    pay_phone = None
    if form.is_valid() and form.cleaned_data["pay_phone"].strip():
        try:
            pay_phone = normalize_phone(form.cleaned_data["pay_phone"])
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect("dashboard:order", pk=pk)
    try:
        txn, resumed = initiate_mpesa_payment(order, pay_phone=pay_phone)
    except PaymentError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            ("A request was already sent a moment ago. " if resumed else f"M-Pesa request for KSh {txn.amount:,} sent to {txn.phone}. ")
            + "Ask the customer to enter their M-Pesa PIN. This page updates when the payment arrives.",
        )
    return redirect("dashboard:order", pk=pk)


@staff_required
@require_POST
def order_note(request, pk):
    order = get_object_or_404(Order, pk=pk)
    order.internal_notes = request.POST.get("internal_notes", "")[:2000]
    order.save(update_fields=["internal_notes", "updated_at"])
    messages.success(request, "Note saved. Only you and your team can see it.")
    return redirect("dashboard:order", pk=pk)
