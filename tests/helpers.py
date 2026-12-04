from datetime import date

from apps.accounts.models import Role, User
from apps.clients.models import Client, GSTRegistration
from apps.compliance.models import ClientService, Service
from apps.core.india import gstin_check_char


def gstin(state, pan, entity="1"):
    first = f"{state}{pan}{entity}Z"
    return first + gstin_check_char(first)


def user(username, role=Role.ACCOUNTANT, **kw):
    return User.objects.create_user(username=username, password="Str0ng-pass!", role=role,
                                    first_name=kw.pop("first_name", username.title()), **kw)


def client(file_no="M3", name="Maa Test Traders", constitution="PROPRIETORSHIP", pan="ABCPE1234F", **kw):
    c = Client(file_no=file_no, name=name, constitution=constitution, pan=pan, **kw)
    c.full_clean()
    c.save()
    return c


def reg(c, state="21", scheme="MONTHLY", **kw):
    r = GSTRegistration(client=c, gstin=gstin(state, c.pan), scheme=scheme, **kw)
    r.full_clean()
    r.save()
    return r


def subscribe(c, code, registration=None, effective_from=date(2025, 4, 1), **kw):
    cs = ClientService(client=c, service=Service.objects.get(code=code), gst_registration=registration,
                       effective_from=effective_from, **kw)
    cs.full_clean()
    cs.save()
    return cs
