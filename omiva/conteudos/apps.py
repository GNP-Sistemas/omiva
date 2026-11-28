from django.apps import AppConfig


class ConteudosConfig(AppConfig):
    name = "omiva.conteudos"

    def ready(self):
        from omiva.conteudos import signals  # noqa: F401
