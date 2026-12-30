from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import reverse_lazy


def staff_required(view):
    """Only logged-in staff users may use the panel."""

    @wraps(view)
    @login_required(login_url=reverse_lazy("dashboard:login"))
    def wrapper(request, *args, **kwargs):
        if not (request.user.is_active and request.user.is_staff):
            return render(request, "dashboard/no_access.html", status=403)
        return view(request, *args, **kwargs)

    return wrapper
