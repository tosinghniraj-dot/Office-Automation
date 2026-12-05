from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse


class LoginRequiredMiddleware:
    """Every page needs a signed-in user, except the sign-in page, static files and the WhatsApp webhook (called by
    Meta; it checks Meta's signature itself and shows nothing). Client data must never be reachable by an anonymous
    visitor."""

    OPEN_PREFIXES = ("/static/", "/favicon.ico")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if (
            request.user.is_authenticated
            or path.startswith(self.OPEN_PREFIXES)
            or path in (reverse("login"), reverse("health"), reverse("comms:whatsapp_webhook"),
                        reverse("office_certificate"))
        ):
            return self.get_response(request)
        return redirect(f"{reverse(settings.LOGIN_URL)}?next={path}")


class SecurityHeadersMiddleware:
    """Content-Security-Policy: scripts only from this app's own files (no inline script), no framing,
    forms post only to this app. Limits the damage any injected text could do."""

    POLICY = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
        "object-src 'none'"
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith("/admin/"):  # Django admin uses its own inline scripts
            response.setdefault("Content-Security-Policy", self.POLICY)
        response.setdefault("Referrer-Policy", "same-origin")
        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response
