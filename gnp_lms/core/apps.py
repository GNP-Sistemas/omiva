from django.apps import AppConfig
from django.db.models import fields
from django.utils.module_loading import autodiscover_modules


class CoreConfig(AppConfig):
    name = "gnp_lms.core"

    def ready(self):
        # Carrega o configuracoes.py de cada app, que registra suas abas e
        # tarefas no painel de configurações (ver core/configuracoes.py).
        autodiscover_modules("configuracoes")

        # Rótulo da opção vazia dos selects. O padrão do Django 6.1
        # ("- Select an option -") ainda não tem tradução para pt-BR; é este
        # o ponto de extensão indicado pelo Django.
        fields.BLANK_CHOICE_LABEL = "- Selecione uma opção -"
