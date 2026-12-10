"""Admin do financeiro, só para consulta: o livro-razão nunca é editado à
mão (uma correção é outro lançamento, por um serviço)."""

from django.contrib import admin

from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import DivergenciaSaldo
from omiva.financeiro.models import Lancamento
from omiva.financeiro.models import Rateio
from omiva.financeiro.models import Repasse


class SoLeituraAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ContaRecebimento)
class ContaRecebimentoAdmin(SoLeituraAdmin):
    list_display = ["id", "usuario", "provedor", "situacao", "data_atualizacao"]
    list_filter = ["provedor", "situacao"]
    search_fields = ["usuario__email", "id_externo"]


@admin.register(Rateio)
class RateioAdmin(SoLeituraAdmin):
    list_display = [
        "pagamento",
        "total_centavos",
        "parcelas",
        "sem_juros",
        "plataforma_centavos",
        "produtor",
        "produtor_centavos",
        "afiliado_centavos",
    ]
    search_fields = ["pagamento__id", "produtor__email"]


@admin.register(Lancamento)
class LancamentoAdmin(SoLeituraAdmin):
    list_display = [
        "id",
        "provedor",
        "usuario",
        "papel",
        "tipo",
        "centavos",
        "liberado_em",
        "parcela",
        "pagamento",
    ]
    list_filter = ["provedor", "papel", "tipo"]
    search_fields = ["usuario__email", "pagamento__id", "chave"]
    ordering = ["-id"]


@admin.register(Repasse)
class RepasseAdmin(SoLeituraAdmin):
    list_display = ["id", "usuario", "provedor", "centavos", "status", "data_criacao"]
    list_filter = ["provedor", "status"]
    search_fields = ["usuario__email", "id_externo", "chave"]


@admin.register(DivergenciaSaldo)
class DivergenciaSaldoAdmin(SoLeituraAdmin):
    list_display = [
        "conta",
        "saldo_gateway_centavos",
        "saldo_livro_centavos",
        "data_criacao",
        "conferida_em",
        "conferida_por",
    ]
    list_filter = ["conta__provedor"]
