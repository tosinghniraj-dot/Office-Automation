from django.contrib import admin
from django.urls import include, path

from apps.accounts import views as account_views
from apps.core import views as core_views

admin.site.site_header = "Office Automation — data administration"

urlpatterns = [
    path("", core_views.dashboard, name="dashboard"),
    path("search/", core_views.search, name="search"),
    path("audit-trail/", core_views.activity_log, name="activity_log"),
    path("audit-trail/verify/", core_views.verify_audit_chain, name="verify_chain"),
    path("connect/", core_views.connect_devices, name="connect"),
    path("connect/office-ca.crt", core_views.office_certificate, name="office_certificate"),
    path("settings/firm/", core_views.firm_settings, name="firm_settings"),
    path("health/", core_views.health, name="health"),
    path("login/", account_views.login_view, name="login"),
    path("logout/", account_views.logout_view, name="logout"),
    path("staff/", include("apps.accounts.urls")),
    path("clients/", include("apps.clients.urls")),
    path("compliance/", include("apps.compliance.urls")),
    path("work/", include("apps.work.urls")),
    path("messages/", include("apps.comms.urls")),
    path("reports/", include("apps.reports.urls")),
    path("billing/", include("apps.billing.urls")),
    path("vault/", include("apps.vault.urls")),
    path("history/", include("apps.history.urls")),
    path("notices/", include("apps.notices.urls")),
    path("admin/", admin.site.urls),
]

handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
