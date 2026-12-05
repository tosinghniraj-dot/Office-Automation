from django.apps import AppConfig


class VaultConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.vault"
    verbose_name = "Credential vault"

    def ready(self):
        from django.contrib.auth.signals import user_logged_out

        from apps.vault import keyring

        user_logged_out.connect(keyring.on_logout, dispatch_uid="vault_lock_on_logout")
