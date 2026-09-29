from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules


class CoreConfig(AppConfig):
    name = "gnp_lms.core"

    def ready(self):
        # Carrega o configuracoes.py de cada app, que registra suas abas e
        # tarefas no painel de configurações (ver core/configuracoes.py).
        autodiscover_modules("configuracoes")
