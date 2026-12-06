from django.urls import path

from apps.billing import views

app_name = "billing"
urlpatterns = [
    path("", views.invoices, name="invoices"),
    path("new/", views.invoice_new, name="invoice_new"),
    path("drafts/", views.drafts_bulk, name="drafts_bulk"),
    path("invoice/<int:pk>/", views.invoice, name="invoice"),
    path("invoice/<int:pk>/issue/", views.invoice_issue, name="invoice_issue"),
    path("invoice/<int:pk>/cancel/", views.invoice_cancel, name="invoice_cancel"),
    path("invoice/<int:pk>/delete/", views.invoice_delete, name="invoice_delete"),
    path("invoice/<int:pk>/print/", views.invoice_print, name="invoice_print"),
    path("register.xlsx", views.register_xlsx, name="register"),
    path("receipts/", views.receipts, name="receipts"),
    path("receipts/new/", views.receipt_new, name="receipt_new"),
    path("receipts/<int:pk>/cancel/", views.receipt_cancel, name="receipt_cancel"),
    path("on-account/<int:client_pk>/", views.apply_on_account, name="apply_on_account"),
    path("outstanding/", views.outstanding, name="outstanding"),
    path("profitability/", views.profitability, name="profitability"),
    path("settings/", views.billing_settings, name="settings"),
    path("tally/", views.tally, name="tally"),
    path("tally/settings/", views.tally_settings, name="tally_settings"),
]
