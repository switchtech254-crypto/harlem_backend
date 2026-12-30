from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

admin.site.site_header = "Harlem Store Admin"
admin.site.site_title = "Harlem Store"
admin.site.index_title = "Manage the store"


from django.http import JsonResponse
from django.urls import path

def health_check(request):
    return JsonResponse({
        "status": "healthy",
        "service": "django-backend"
    })

urlpatterns = [
    path("admin/", admin.site.urls), # the full technical admin (unchanged)
    path("manage/", include("apps.dashboard.urls")),  # the simple shop panel for the shop owner

    path("health/", health_check, name="health-check"),

    path(
        "api/",
        include(
            [
                path("", include("apps.core.urls")),
                path("", include("apps.catalog.urls")),
                path("", include("apps.storefront.urls")),
                path("", include("apps.orders.urls")),
                path("", include("apps.contact.urls")),
                path("", include("apps.payments.urls")),
                path("schema/", SpectacularAPIView.as_view(), name="schema"),
                path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
            ]
        ),
    ),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
