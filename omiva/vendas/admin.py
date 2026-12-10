from django.contrib import admin

from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoDesconto
from omiva.vendas.models import PedidoHistorico
from omiva.vendas.models import PedidoItem


class HistoricoReadOnlyMixin:
    """Historico é gerado pela aplicação a partir de transições de status;
    não deve ser criado nem editado manualmente pelo admin.
    """

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class BloqueadoAposPagamentoMixin:
    """Itens e descontos são a base do preço cobrado; depois de um pagamento
    aprovado não podem mais ser alterados pelo admin."""

    def _pedido_pago(self, obj):
        return obj is not None and obj.pagamentos.filter(status="aprovado").exists()

    def has_add_permission(self, request, obj=None):
        return not self._pedido_pago(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not self._pedido_pago(obj) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return not self._pedido_pago(obj) and super().has_delete_permission(
            request, obj
        )


class PedidoItemInline(BloqueadoAposPagamentoMixin, admin.TabularInline):
    model = PedidoItem
    extra = 0


class PedidoDescontoInline(BloqueadoAposPagamentoMixin, admin.TabularInline):
    model = PedidoDesconto
    extra = 0


class PedidoHistoricoInline(HistoricoReadOnlyMixin, admin.TabularInline):
    model = PedidoHistorico
    extra = 0


@admin.register(Cupom)
class CupomAdmin(admin.ModelAdmin):
    list_display = [
        "codigo",
        "produtor",
        "tipo",
        "valor",
        "data_inicio",
        "data_fim",
        "uso_maximo",
        "ativo",
    ]
    list_filter = ["ativo", "tipo"]
    search_fields = [
        "codigo",
        "produtor__usuario__nome_completo",
        "produtor__usuario__email",
    ]
    autocomplete_fields = ["produtor", "produtos"]
    ordering = ["-data_criacao"]


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "usuario",
        "preco",
        "data_criacao",
        "data_atualizacao",
        "cancelado_em",
    ]
    search_fields = ["usuario__nome_completo", "usuario__email", "afiliacao__codigo"]
    ordering = ["-data_criacao"]
    # A afiliação é congelada no checkout (#10): o admin só mostra.
    readonly_fields = ["preco", "cancelado_em", "afiliacao", "comissao_afiliado"]
    inlines = [PedidoItemInline, PedidoDescontoInline, PedidoHistoricoInline]


@admin.register(PedidoItem)
class PedidoItemAdmin(admin.ModelAdmin):
    list_display = ["pedido", "produto", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["pedido__id", "pedido__usuario__nome_completo"]
    ordering = ["-data_criacao"]


@admin.register(PedidoDesconto)
class PedidoDescontoAdmin(admin.ModelAdmin):
    list_display = ["pedido", "cupom", "valor", "data_criacao"]
    search_fields = ["pedido__id", "cupom__codigo"]
    ordering = ["-data_criacao"]


@admin.register(PedidoHistorico)
class PedidoHistoricoAdmin(HistoricoReadOnlyMixin, admin.ModelAdmin):
    list_display = ["pedido", "status_anterior", "status_novo", "data_criacao"]
    search_fields = ["pedido__id"]
    ordering = ["-data_criacao"]
