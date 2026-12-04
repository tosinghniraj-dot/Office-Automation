from django.contrib import admin

from apps.compliance.models import ClientService, DueDateOverride, Service

admin.site.register([Service, ClientService, DueDateOverride])
