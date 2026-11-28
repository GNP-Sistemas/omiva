from django.apps import AppConfig


class PagamentosConfig(AppConfig):
    name = "omiva.pagamentos"

    def ready(self):
        from omiva.pagamentos import checks  # noqa: F401 (registra os system checks)
