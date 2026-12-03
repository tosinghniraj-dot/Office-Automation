from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse


class LoginRequiredMiddleware:
    """Every page needs a signed-in user, except the sign-in page and static files.
    Client data must never be reachable by an anonymous visitor."""

    OPEN_PREFIXES = ("/static/", "/favicon.ico")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if (
            request.user.is_authenticated
            or path.startswith(self.OPEN_PREFIXES)
            or path in (reverse("login"), reverse("health"))
        ):
            return self.get_response(request)
        return redirect(f"{reverse(settings.LOGIN_URL)}?next={path}")
