from django.contrib import admin
from gnp_lms.conteudos.models import Arquivo


@admin.register(Arquivo)
class ArquivoAdmin(admin.ModelAdmin):
    list_display = ["nome", "arquivo_url", "data_criacao", "data_atualizacao"]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]
