from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from apps.catalog.models import Category, Product

from .access import staff_required
from .forms import ProductForm, product_formsets
from .helpers import low_stock_variants, page, paginate


@staff_required
def products(request):
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")
    show = request.GET.get("show", "all")
    qs = Product.objects.select_related("category").prefetch_related("images", "variants").annotate(total_stock=Sum("variants__stock"))
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q))
    if category.isdigit():
        qs = qs.filter(category_id=int(category))
    if show == "hidden":
        qs = qs.filter(is_active=False)
    elif show == "low":
        qs = qs.filter(pk__in=low_stock_variants().values("product_id"))
    counts = Product.objects.aggregate(all=Count("id"), hidden=Count("id", filter=Q(is_active=False)))
    counts["low"] = low_stock_variants().values("product_id").distinct().count()
    return page(
        request, "dashboard/products.html", q=q, category=category, show=show,
        product_counts=counts, categories=Category.objects.all(), rows=paginate(request, qs.order_by("name"), 15),
        low=settings.LOW_STOCK_THRESHOLD,
    )


@staff_required
def product_edit(request, pk=None):
    product = get_object_or_404(Product, pk=pk) if pk else Product()
    posting = request.method == "POST"
    form = ProductForm(request.POST if posting else None, instance=product)
    sizes, photos = product_formsets(product if pk else None, request.POST if posting else None, request.FILES if posting else None)

    if posting and form.is_valid():
        # the formsets need a saved product, so validate them against the instance first
        saved = form.save(commit=False)  # (a new product gets its web address / slug here)
        sizes.instance = photos.instance = saved
        if sizes.is_valid() and photos.is_valid():
            saved.save()
            sizes.instance = photos.instance = saved
            sizes.save()
            photos.save()
            messages.success(request, f"Saved ✔  “{saved.name}” {'is now in your shop' if saved.is_active else 'is saved but hidden from customers'}.")
            return redirect("dashboard:products")
    if posting:
        messages.error(request, "Some things need fixing. They are marked in red below.")
    return page(request, "dashboard/product_form.html", form=form, sizes=sizes, photos=photos, product=product if pk else None)


@staff_required
@require_POST
def product_toggle(request, pk):
    product = get_object_or_404(Product, pk=pk)
    product.is_active = not product.is_active
    product.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"“{product.name}” is now {'showing in' if product.is_active else 'hidden from'} the shop.")
    return redirect(request.POST.get("next") or "dashboard:products")
