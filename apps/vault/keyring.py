"""
Who holds the vault key, and who may use it.

The key exists in memory only while a Partner has unlocked the vault, and only as long as that Partner's
sign-in session is alive (12 hours at most). Partner sign-out, a server restart, or "Lock" drops it.
"""
import secrets
import threading
from datetime import timedelta

from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from apps.vault import crypto
from apps.vault.crypto import VaultError
from apps.vault.models import Credential, VaultEvent, VaultKey

MAX_UNLOCK = timedelta(hours=12)
MIN_PASSPHRASE = 12
CHECK = b"office-vault-check"

_lock = threading.RLock()
_lease = {}  # key, user_id, session_key, since


def is_set_up():
    return VaultKey.objects.exists()


def _record():
    return VaultKey.objects.order_by("pk").first()


def _event(user, text):
    VaultEvent.objects.create(user=user if getattr(user, "pk", None) else None, text=text[:200])


def check_passphrase(passphrase, user):
    if len(passphrase or "") < MIN_PASSPHRASE:
        raise VaultError(f"The recovery passphrase needs at least {MIN_PASSPHRASE} characters "
                         "(a short sentence is easiest to keep).")
    if user.check_password(passphrase):
        raise VaultError("Use a recovery passphrase different from your sign-in password.")


@transaction.atomic
def setup(user, passphrase, request=None):
    if not user.is_partner:
        raise VaultError("Only a Partner can set up the vault.")
    if is_set_up():
        raise VaultError("The vault is already set up.")
    check_passphrase(passphrase, user)
    key = crypto.new_key()
    salt, recovery = crypto.wrap_with_passphrase(key, passphrase)
    VaultKey.objects.create(dpapi_blob=crypto.dpapi(key) if crypto.dpapi_available() else None,
                            recovery_blob=recovery, recovery_salt=salt, check_blob=crypto.seal(key, CHECK, b"check"),
                            created_by=user)
    _event(user, "Vault set up")
    _grant(key, user, request)


def _verify(key, rec):
    try:
        return crypto.open_sealed(key, rec.check_blob, b"check") == CHECK
    except VaultError:
        return False


def _grant(key, user, request):
    with _lock:
        _lease.clear()
        _lease.update(key=key, user_id=user.pk, since=timezone.now(),
                      session_key=getattr(getattr(request, "session", None), "session_key", None))


def unlock(user, password=None, passphrase=None, request=None):
    """Daily unlock: the Partner's own sign-in password (Windows protects the key for this PC). On another PC,
    or when Windows cannot open the key, the recovery passphrase."""
    if not user.is_partner:
        raise VaultError("Only a Partner can unlock the vault.")
    rec = _record()
    if rec is None:
        raise VaultError("The vault is not set up yet.")
    if passphrase:
        key = crypto.unwrap_with_passphrase(rec.recovery_blob, rec.recovery_salt, passphrase)
        if not _verify(key, rec):
            raise VaultError("The recovery passphrase is not correct.")
        how = "recovery passphrase"
        if crypto.dpapi_available():  # e.g. a new PC: protect the key for this Windows account from now on
            rec.dpapi_blob = crypto.dpapi(key)
            rec.save(update_fields=["dpapi_blob"])
            how += "; key protected for this Windows account"
    else:
        if not user.check_password(password or ""):
            raise VaultError("Your sign-in password is not correct.")
        if not rec.dpapi_blob or not crypto.dpapi_available():
            raise VaultError("On this computer the vault opens only with the recovery passphrase.")
        key = crypto.dpapi(rec.dpapi_blob, decrypt=True)
        if not _verify(key, rec):
            raise VaultError("Windows returned a wrong key. Unlock with the recovery passphrase.")
        how = "Partner password"
    _grant(key, user, request)
    _event(user, f"Vault unlocked ({how})")


def lock(user=None, reason="Locked"):
    with _lock:
        was = bool(_lease)
        _lease.clear()
    if was:
        _event(user, f"Vault locked — {reason}")


def on_logout(sender, request, user, **kw):
    if user is not None and _lease.get("user_id") == user.pk:
        lock(user, "Partner signed out")


def _key():
    """The vault key if the unlock is still valid, else None (and the lease is dropped)."""
    with _lock:
        if not _lease:
            return None
        from apps.accounts.models import User

        ok = timezone.now() - _lease["since"] < MAX_UNLOCK
        u = User.objects.filter(pk=_lease["user_id"], is_active=True).first() if ok else None
        ok = ok and u is not None and u.is_partner
        sk = _lease.get("session_key")
        if ok and sk:
            ok = Session.objects.filter(session_key=sk, expire_date__gt=timezone.now()).exists()
        if not ok:
            _lease.clear()
            _event(None, "Vault locked — the unlocking Partner's sign-in ended or 12 hours passed")
            return None
        return _lease["key"]


def status():
    key = _key()
    if not key:
        return dict(unlocked=False)
    from apps.accounts.models import User

    return dict(unlocked=True, by=User.objects.filter(pk=_lease["user_id"]).first(), since=_lease["since"])


def require_key():
    key = _key()
    if key is None:
        raise VaultError("The vault is locked. A Partner must unlock it (Credential vault → Unlock).")
    return key


def change_passphrase(user, old, new):
    if not user.is_partner:
        raise VaultError("Only a Partner can change the recovery passphrase.")
    rec = _record()
    key = crypto.unwrap_with_passphrase(rec.recovery_blob, rec.recovery_salt, old)
    if not _verify(key, rec):
        raise VaultError("The current recovery passphrase is not correct.")
    check_passphrase(new, user)
    rec.recovery_salt, rec.recovery_blob = crypto.wrap_with_passphrase(key, new)
    rec.recovery_changed_at = timezone.now()
    rec.save()
    _event(user, "Recovery passphrase changed")


# ── passwords ───────────────────────────────────────────────────────────────

def encrypt(cred, password):
    return crypto.seal(require_key(), password.encode("utf-8"), cred.context)


def decrypt(cred, blob=None):
    return crypto.open_sealed(require_key(), blob if blob is not None else cred.secret, cred.context).decode("utf-8")


def set_password(cred, password, user):
    """Store a new password; the old one is kept (encrypted) for 30 days so a mistake can be undone."""
    if not password or len(password) > 256:
        raise VaultError("Enter the password (at most 256 characters).")
    blob = encrypt(cred, password)
    if cred.pk and cred.secret:
        cred.previous_secret = cred.secret
        cred.previous_until = timezone.now() + timedelta(days=30)
    cred.secret = blob
    cred.changed_at, cred.changed_by = timezone.now(), user
    cred.status, cred.status_at = Credential.Status.UNKNOWN, timezone.now()


def purge_old_previous():
    """Previous passwords are dropped after 30 days (called by the automation)."""
    return Credential.objects.filter(previous_until__lt=timezone.now()).update(previous_secret=None, previous_until=None)


def random_token():
    return secrets.token_urlsafe(24)
