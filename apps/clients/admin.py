from django.contrib import admin

from apps.clients.models import Client, ClientContact, ClientGroup, DigitalSignature, GSTRegistration

admin.site.register([ClientGroup, GSTRegistration, ClientContact, DigitalSignature])


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("file_no", "name", "constitution", "pan", "status")
    search_fields = ("file_no", "name", "pan")
    list_filter = ("status", "constitution")
