from django.apps import AppConfig


class PagamentosConfig(AppConfig):
    name = "gnp_lms.pagamentos"

    def ready(self):
        from gnp_lms.pagamentos import checks  # noqa: F401 (registra os system checks)
