from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Review
from apps.contact.models import ContactMessage
from apps.orders.models import Order, Payment
from apps.payments.models import MpesaTransaction

from .access import staff_required
from .helpers import nav_counts, page, paginate

MAX_LOGIN_FAILURES = 8
LOCKOUT_SECONDS = 15 * 60


class PanelAuthForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Wrong username or password. Please check them and try again.",
    }


class PanelLoginView(LoginView):
    template_name = "dashboard/login.html"
    authentication_form = PanelAuthForm
    redirect_authenticated_user = True
    next_page = reverse_lazy("dashboard:home")  # where to go after logging in

    def _key(self, request):
        ip = request.META.get("REMOTE_ADDR", "?")
        return f"dash-login:{ip}:{request.POST.get('username', '').strip().lower()[:60]}"

    def post(self, request, *args, **kwargs):
        key = self._key(request)
        if cache.get(key, 0) >= MAX_LOGIN_FAILURES:
            form = self.get_form()
            form.add_error(None, "Too many wrong attempts. Please wait 15 minutes and try again.")
            return self.form_invalid(form)
        response = super().post(request, *args, **kwargs)
        if request.user.is_authenticated:
            cache.delete(key)
        else:
            cache.set(key, cache.get(key, 0) + 1, LOCKOUT_SECONDS)
        return response


class PanelPasswordChange(PasswordChangeView):
    template_name = "dashboard/password.html"
    success_url = reverse_lazy("dashboard:home")

    def form_valid(self, form):
        messages.success(self.request, "Your password was changed.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "counts": nav_counts()}


# ---------------------------------------------------------------- home
@staff_required
def home(request):
    today = timezone.localdate()
    confirmed = Payment.objects.filter(status=Payment.Status.CONFIRMED)
    received_today = confirmed.filter(paid_at__date=today).aggregate(s=Sum("amount"))["s"] or 0

    # last 7 days of money received, for the little bar chart
    start = today - timedelta(days=6)
    by_day = {
        r["d"]: r["s"]
        for r in confirmed.filter(paid_at__date__gte=start)
        .annotate(d=TruncDate("paid_at")).values("d").annotate(s=Sum("amount"))
    }
    days = [start + timedelta(days=i) for i in range(7)]
    amounts = [by_day.get(d, 0) for d in days]
    top = max(amounts) or 1
    chart = [{"label": d.strftime("%a"), "amount": a, "pct": max(4, round(a / top * 100)) if a else 2, "today": d == today}
             for d, a in zip(days, amounts)]

    counts = nav_counts()
    waiting_payment = Order.objects.filter(
        status__in=[Order.Status.CONFIRMED, Order.Status.PROCESSING, Order.Status.READY],
        payment_status__in=[Order.PaymentStatus.UNPAID, Order.PaymentStatus.PARTIAL],
    ).count()
    todo = [
        {"n": counts["new_orders"], "text": "new order{s} waiting to be confirmed", "url": "dashboard:orders", "q": "?tab=new", "go": "Open orders"},
        {"n": waiting_payment, "text": "confirmed order{s} not fully paid yet", "url": "dashboard:orders", "q": "?tab=active", "go": "See orders"},
        {"n": counts["new_messages"], "text": "customer message{s} to reply to", "url": "dashboard:inbox", "q": "", "go": "Read messages"},
        {"n": counts["low_stock"], "text": "product{s} running low on stock", "url": "dashboard:products", "q": "?show=low", "go": "Check stock"},
        {"n": counts["pending_reviews"], "text": "review{s} waiting for your OK", "url": "dashboard:reviews", "q": "", "go": "Review them"},
        {"n": counts["payment_checks"], "text": "M-Pesa payment{s} that need a quick check", "url": "dashboard:payments", "q": "?tab=attempts&filter=check", "go": "Check payments"},
    ]
    for t in todo:
        t["text"] = t["text"].replace("{s}", "" if t["n"] == 1 else "s")

    hour = timezone.localtime().hour
    return page(
        request, "dashboard/home.html",
        greeting="Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening",
        today=today,
        received_today=received_today,
        orders_today=Order.objects.filter(created_at__date=today).exclude(status=Order.Status.CANCELLED).count(),
        week_total=sum(amounts),
        chart=chart,
        todo=[t for t in todo if t["n"]],
        recent=Order.objects.order_by("-created_at")[:6],
    )


@staff_required
def counts_json(request):
    return JsonResponse(nav_counts())


@staff_required
def help_page(request):
    return page(request, "dashboard/help.html")


# ---------------------------------------------------------------- payments
@staff_required
def payments(request):
    tab = request.GET.get("tab", "received")
    today = timezone.localdate()
    if tab == "attempts":
        flt = request.GET.get("filter", "all")
        qs = MpesaTransaction.objects.select_related("order")
        if flt == "check":
            qs = qs.filter(needs_review=True)
        elif flt == "problems":
            qs = qs.filter(status__in=["failed", "cancelled", "timeout"])
        return page(request, "dashboard/payments.html", tab=tab, filter=flt, rows=paginate(request, qs))

    period = request.GET.get("period", "7")
    qs = Payment.objects.filter(status=Payment.Status.CONFIRMED).select_related("order")
    if period == "today":
        qs = qs.filter(paid_at__date=today)
    elif period in ("7", "30"):
        qs = qs.filter(paid_at__date__gte=today - timedelta(days=int(period) - 1))
    return page(request, "dashboard/payments.html", tab="received", period=period,
                total=qs.aggregate(s=Sum("amount"))["s"] or 0, rows=paginate(request, qs))


@staff_required
@require_POST
def payment_checked(request, pk):
    MpesaTransaction.objects.filter(pk=pk).update(needs_review=False)
    messages.success(request, "Marked as checked.")
    return redirect(request.POST.get("next") or "dashboard:payments")


# ---------------------------------------------------------------- customer messages
@staff_required
def inbox(request):
    tab = request.GET.get("tab", "new")
    S = ContactMessage.Status
    qs = ContactMessage.objects.select_related("product")
    qs = qs.filter(status__in=[S.NEW, S.IN_PROGRESS]) if tab == "new" else qs.filter(status__in=[S.RESOLVED, S.SPAM])
    tabs = ContactMessage.objects.aggregate(new=Count("id", filter=Q(status__in=[S.NEW, S.IN_PROGRESS])),
                                            done=Count("id", filter=Q(status__in=[S.RESOLVED, S.SPAM])))
    return page(request, "dashboard/inbox.html", tab=tab, tabs=tabs, rows=paginate(request, qs, 15))


@staff_required
@require_POST
def inbox_action(request, pk, action):
    msg = get_object_or_404(ContactMessage, pk=pk)
    S = ContactMessage.Status
    target = {"done": S.RESOLVED, "reopen": S.NEW, "spam": S.SPAM}.get(action)
    if target is None:
        return redirect("dashboard:inbox")
    msg.status = target
    msg.assigned_to = request.user if target == S.RESOLVED else msg.assigned_to
    msg.save(update_fields=["status", "assigned_to", "updated_at"])
    messages.success(request, {"done": "Marked as done.", "reopen": "Moved back to New.", "spam": "Marked as spam."}[action])
    return redirect(f"{reverse_lazy('dashboard:inbox')}?tab={'new' if action == 'reopen' else request.POST.get('tab', 'new')}")


# ---------------------------------------------------------------- reviews
@staff_required
def reviews(request):
    tab = request.GET.get("tab", "waiting")
    qs = Review.objects.select_related("product").filter(is_approved=(tab == "approved"))
    tabs = Review.objects.aggregate(waiting=Count("id", filter=Q(is_approved=False)), approved=Count("id", filter=Q(is_approved=True)))
    return page(request, "dashboard/reviews.html", tab=tab, tabs=tabs, rows=paginate(request, qs, 15))


@staff_required
@require_POST
def review_action(request, pk, action):
    review = get_object_or_404(Review, pk=pk)
    if action == "approve":
        review.is_approved = True
        review.save(update_fields=["is_approved", "updated_at"])
        messages.success(request, "Review approved: it now shows on the product page.")
    elif action == "hide":
        review.is_approved = False
        review.save(update_fields=["is_approved", "updated_at"])
        messages.success(request, "Review hidden from customers.")
    elif action == "delete":
        review.delete()
        messages.success(request, "Review deleted.")
    return redirect(f"{reverse_lazy('dashboard:reviews')}?tab={request.POST.get('tab', 'waiting')}")
