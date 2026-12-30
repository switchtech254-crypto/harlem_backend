from django.contrib.auth.views import LogoutView
from django.urls import path
from django.shortcuts import redirect

from . import views_core as core
from . import views_discounts as disc
from . import views_orders as orders
from . import views_products as prod

app_name = "dashboard"

urlpatterns = [
    path("", core.home, name="home"),
    path("login/", core.PanelLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="dashboard:login"), name="logout"),
    path("password/", core.PanelPasswordChange.as_view(), name="password"),
    path("counts/", core.counts_json, name="counts"),
    path("help/", core.help_page, name="help"),

    path("orders/", orders.orders, name="orders"),
    path("orders/<int:pk>/", orders.order_detail, name="order"),
    path("orders/<int:pk>/print/", orders.order_print, name="order_print"),
    path("orders/<int:pk>/status/", orders.order_set_status, name="order_status"),
    path("orders/<int:pk>/payment/", orders.order_record_payment, name="order_payment"),
    path("orders/<int:pk>/mpesa/", orders.order_request_mpesa, name="order_mpesa"),
    path("orders/<int:pk>/note/", orders.order_note, name="order_note"),

    path("products/", prod.products, name="products"),
    path("products/new/", prod.product_edit, name="product_new"),
    path("products/<int:pk>/", prod.product_edit, name="product"),
    path("products/<int:pk>/toggle/", prod.product_toggle, name="product_toggle"),

    path("payments/", core.payments, name="payments"),
    path("payments/<int:pk>/checked/", core.payment_checked, name="payment_checked"),

    path("messages/", core.inbox, name="inbox"),
    path("messages/<int:pk>/<str:action>/", core.inbox_action, name="inbox_action"),

    path("reviews/", core.reviews, name="reviews"),
    path("reviews/<int:pk>/<str:action>/", core.review_action, name="review_action"),

    path("discounts/", disc.discounts, name="discounts"),
    path("discounts/new/", disc.discount_edit, name="discount_new"),
    path("discounts/<int:pk>/", disc.discount_edit, name="discount"),
    path("discounts/<int:pk>/toggle/", disc.discount_toggle, name="discount_toggle"),

    path("<path:rest>", lambda request, rest: redirect("dashboard:home"), name="fallback"),  # typos land on Home
]
