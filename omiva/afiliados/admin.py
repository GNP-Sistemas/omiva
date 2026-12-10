"""Admin da afiliação, só para consulta: as decisões são do produtor, na
aba "Afiliados" do produto, e passam por afiliados.services."""

from django.contrib import admin

from omiva.afiliados.models import Afiliacao
from omiva.financeiro.admin import SoLeituraAdmin


@admin.register(Afiliacao)
class AfiliacaoAdmin(SoLeituraAdmin):
    list_display = ["codigo", "usuario", "produto", "status", "data_criacao"]
    list_filter = ["status"]
    search_fields = [
        "codigo",
        "usuario__email",
        "usuario__nome_completo",
        "produto__nome",
    ]
    ordering = ["-data_criacao"]
