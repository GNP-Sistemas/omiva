from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class UsuariosConfig(AppConfig):
    name = "gnp_lms.usuarios"
    verbose_name = _("Usuarios")

    def ready(self):
        """
        Override this method in subclasses to run code when Django starts.
        """
