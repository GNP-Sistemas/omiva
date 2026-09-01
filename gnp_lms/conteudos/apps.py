from django.apps import AppConfig


class ConteudosConfig(AppConfig):
    name = "gnp_lms.conteudos"

    def ready(self):
        from gnp_lms.conteudos import signals  # noqa: F401
