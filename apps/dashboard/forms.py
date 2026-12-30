import io
import os
import re

from django import forms
from django.core.files.base import ContentFile
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.text import slugify
from PIL import Image, ImageOps

from apps.catalog.models import Product, ProductImage, ProductVariant
from apps.orders.models import Payment, PromoCode

MAX_SIDE = 2000  # px; plenty for a product page, small enough to load fast


def optimize_upload(upload):
    """Phone photos are huge and often sideways: straighten them and shrink them for the web."""
    upload.seek(0)
    try:
        img = ImageOps.exif_transpose(Image.open(upload))
    except Exception:
        raise forms.ValidationError("That file doesn't look like a picture. Please use a JPG or PNG photo.") from None
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    if has_alpha:
        img.convert("RGBA").save(buf, "PNG", optimize=True)
        ext = "png"
    else:
        img.convert("RGB").save(buf, "JPEG", quality=85, optimize=True, progressive=True)
        ext = "jpg"
    base = os.path.splitext(os.path.basename(upload.name))[0][:60] or "photo"
    return ContentFile(buf.getvalue(), name=f"{base}.{ext}")


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ["name", "category", "description", "price", "sale_price", "is_active", "track_inventory"]
        labels = {
            "name": "Product name",
            "category": "Category",
            "description": "Description",
            "price": "Normal price (KSh)",
            "sale_price": "Sale price (KSh), optional",
            "is_active": "Show this item in the shop",
            "track_inventory": "I count stock for this item",
        }
        help_texts = {
            "description": "A few short sentences customers will read. What is it, what is it made of, who is it for?",
            "sale_price": "Leave empty if it is not on sale. It must be lower than the normal price.",
            "is_active": "Untick to hide it from customers without deleting it.",
            "track_inventory": "Untick for things like printing or branding, where stock never runs out.",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 5}), "price": forms.NumberInput(attrs={"min": 1, "inputmode": "numeric"}),
                   "sale_price": forms.NumberInput(attrs={"min": 1, "inputmode": "numeric"})}

    def save(self, commit=True):
        product = super().save(commit=False)
        if not product.pk and not product.slug:
            base = slugify(product.name)[:90] or "product"
            slug, n = base, 2
            while Product.objects.filter(slug=slug).exists():
                slug, n = f"{base}-{n}", n + 1
            product.slug = slug
        if commit:
            product.save()
        return product


class SizeStockFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = [f.cleaned_data for f in self.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")]
        if len(rows) > 1 and any(not (r.get("size") or "").strip() for r in rows):
            raise forms.ValidationError(
                "When an item comes in several sizes, every row needs a size. "
                "If it has no sizes, use just one row and leave the size empty."
            )

    def _number(self, form):
        form.instance.sort_order = self.forms.index(form)

    def save_new(self, form, commit=True):
        self._number(form)
        return super().save_new(form, commit)

    def save_existing(self, form, obj, commit=True):
        self._number(form)
        return super().save_existing(form, obj, commit)


class SizeForm(forms.ModelForm):
    size = forms.CharField(max_length=20, required=False, label="Size", widget=forms.TextInput(attrs={"placeholder": "e.g. M or 42"}))
    stock = forms.IntegerField(min_value=0, initial=0, label="How many in stock", widget=forms.NumberInput(attrs={"inputmode": "numeric"}))

    class Meta:
        model = ProductVariant
        fields = ["size", "stock"]

    def clean_size(self):
        return (self.cleaned_data.get("size") or "").strip()


class PhotoForm(forms.ModelForm):
    image = forms.ImageField(label="Photo", error_messages={"invalid_image": "That file doesn't look like a picture. Please use a JPG or PNG photo."})

    class Meta:
        model = ProductImage
        fields = ["image"]

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image and hasattr(image, "content_type"):  # a NEW upload (not the saved one)
            return optimize_upload(image)
        return image


class PhotoFormSet(BaseInlineFormSet):
    def _prepare(self, form):
        form.instance.sort_order = self.forms.index(form)
        form.instance.alt_text = self.instance.name

    def save_new(self, form, commit=True):
        self._prepare(form)
        return super().save_new(form, commit)

    def save_existing(self, form, obj, commit=True):
        self._prepare(form)
        return super().save_existing(form, obj, commit)


def product_formsets(product, data=None, files=None):
    sizes = inlineformset_factory(Product, ProductVariant, form=SizeForm, formset=SizeStockFormSet, extra=4, can_delete=True)
    photos = inlineformset_factory(Product, ProductImage, form=PhotoForm, formset=PhotoFormSet, extra=3, can_delete=True)
    return (
        sizes(data, instance=product, prefix="sizes"),
        photos(data, files, instance=product, prefix="photos"),
    )


class DiscountForm(forms.ModelForm):
    valid_until = forms.DateTimeField(
        required=False, label="Stops working on (optional)",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M"],
    )

    class Meta:
        model = PromoCode
        fields = ["code", "discount_type", "value", "min_order_amount", "first_purchase_only", "usage_limit", "valid_until", "is_active"]
        labels = {
            "code": "The code customers type",
            "discount_type": "Type of discount",
            "value": "How much",
            "min_order_amount": "Minimum order (KSh), 0 for none",
            "first_purchase_only": "Only for a customer's first order",
            "usage_limit": "Can be used this many times in total (optional)",
            "is_active": "Switched on",
        }
        help_texts = {"value": "A percentage (e.g. 10 for 10%) or an amount in KSh, depending on the type above."}

    def clean_code(self):
        code = (self.cleaned_data["code"] or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
            raise forms.ValidationError("Use 3 to 32 letters or numbers, no spaces. For example WELCOME10.")
        clash = PromoCode.objects.filter(code=code).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("You already have a code with that name.")
        return code

    def clean(self):
        data = super().clean()
        if data.get("discount_type") == "percent" and data.get("value") and not (1 <= data["value"] <= 100):
            self.add_error("value", "A percentage must be between 1 and 100.")
        if data.get("value") is not None and data["value"] < 1:
            self.add_error("value", "Enter an amount of at least 1.")
        return data


class RecordPaymentForm(forms.Form):
    METHODS = [("cash", "Cash"), ("mpesa", "M-Pesa (paid to our till/number)"), ("bank", "Bank transfer"), ("other", "Other")]
    method = forms.ChoiceField(choices=METHODS, label="How did they pay?")
    amount = forms.IntegerField(min_value=1, label="Amount received (KSh)", widget=forms.NumberInput(attrs={"inputmode": "numeric"}))
    reference = forms.CharField(required=False, max_length=60, label="M-Pesa code or note (optional)")

    def __init__(self, *args, balance=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.balance = balance

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount > self.balance:
            raise forms.ValidationError(f"That's more than the KSh {self.balance:,} still owed on this order.")
        return amount


class MpesaRequestForm(forms.Form):
    pay_phone = forms.CharField(required=False, max_length=32, label="Different phone number (optional)")
