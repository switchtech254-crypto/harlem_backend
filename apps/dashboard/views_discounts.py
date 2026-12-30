from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from apps.orders.models import PromoCode

from .access import staff_required
from .forms import DiscountForm
from .helpers import page


@staff_required
def discounts(request):
    return page(request, "dashboard/discounts.html", rows=PromoCode.objects.order_by("-is_active", "-created_at"))


@staff_required
def discount_edit(request, pk=None):
    promo = get_object_or_404(PromoCode, pk=pk) if pk else None
    form = DiscountForm(request.POST or None, instance=promo)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        messages.success(request, f"Saved ✔  Customers can now type {saved.code} at checkout." if saved.is_active else f"Saved. {saved.code} is switched off.")
        return redirect("dashboard:discounts")
    return page(request, "dashboard/discount_form.html", form=form, promo=promo)


@staff_required
@require_POST
def discount_toggle(request, pk):
    promo = get_object_or_404(PromoCode, pk=pk)
    promo.is_active = not promo.is_active
    promo.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"{promo.code} is now {'ON' if promo.is_active else 'OFF'}.")
    return redirect("dashboard:discounts")
