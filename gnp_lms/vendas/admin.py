from django.contrib import admin

from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoDesconto
from gnp_lms.vendas.models import CarrinhoHistorico
from gnp_lms.vendas.models import CarrinhoItem
from gnp_lms.vendas.models import CarrinhoItemAcrescimo
from gnp_lms.vendas.models import CarrinhoItemDesconto
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoDesconto
from gnp_lms.vendas.models import PedidoHistorico
from gnp_lms.vendas.models import PedidoItem
from gnp_lms.vendas.models import PedidoItemAcrescimo
from gnp_lms.vendas.models import PedidoItemDesconto
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem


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


class CarrinhoItemInline(admin.TabularInline):
    model = CarrinhoItem
    extra = 0


class CarrinhoDescontoInline(admin.TabularInline):
    model = CarrinhoDesconto
    extra = 0


class CarrinhoHistoricoInline(HistoricoReadOnlyMixin, admin.TabularInline):
    model = CarrinhoHistorico
    extra = 0


class PromocaoItemInline(admin.TabularInline):
    model = PromocaoItem
    extra = 0


@admin.register(Cupom)
class CupomAdmin(admin.ModelAdmin):
    list_display = [
        "codigo",
        "tipo",
        "valor",
        "data_inicio",
        "data_fim",
        "uso_maximo",
        "ativo",
    ]
    list_filter = ["ativo", "tipo"]
    search_fields = ["codigo"]
    ordering = ["-data_criacao"]


@admin.register(Promocao)
class PromocaoAdmin(admin.ModelAdmin):
    list_display = ["nome", "tipo", "valor", "data_inicio", "data_fim", "ativo"]
    list_filter = ["ativo", "tipo"]
    search_fields = ["nome"]
    ordering = ["-data_criacao"]
    inlines = [PromocaoItemInline]


@admin.register(PromocaoItem)
class PromocaoItemAdmin(admin.ModelAdmin):
    list_display = ["promocao", "produto", "data_criacao"]
    search_fields = ["promocao__nome"]
    ordering = ["-data_criacao"]


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "usuario",
        "carrinho",
        "preco",
        "data_criacao",
        "data_atualizacao",
        "cancelado_em",
    ]
    search_fields = ["usuario__nome", "usuario__email"]
    ordering = ["-data_criacao"]
    readonly_fields = ["preco", "cancelado_em"]
    inlines = [PedidoItemInline, PedidoDescontoInline, PedidoHistoricoInline]


@admin.register(PedidoItem)
class PedidoItemAdmin(admin.ModelAdmin):
    list_display = ["pedido", "produto", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["pedido__id", "pedido__usuario__nome"]
    ordering = ["-data_criacao"]


@admin.register(PedidoItemDesconto)
class PedidoItemDescontoAdmin(admin.ModelAdmin):
    list_display = ["pedido_item", "valor", "data_criacao"]
    search_fields = ["pedido_item__pedido__id"]
    ordering = ["-data_criacao"]


@admin.register(PedidoItemAcrescimo)
class PedidoItemAcrescimoAdmin(admin.ModelAdmin):
    list_display = ["pedido_item", "valor", "data_criacao"]
    search_fields = ["pedido_item__pedido__id"]
    ordering = ["-data_criacao"]


@admin.register(PedidoDesconto)
class PedidoDescontoAdmin(admin.ModelAdmin):
    list_display = ["pedido", "origem", "valor", "data_criacao"]
    search_fields = ["pedido__id", "cupom__codigo", "promocao__nome"]
    ordering = ["-data_criacao"]


@admin.register(PedidoHistorico)
class PedidoHistoricoAdmin(HistoricoReadOnlyMixin, admin.ModelAdmin):
    list_display = ["pedido", "status_anterior", "status_novo", "data_criacao"]
    search_fields = ["pedido__id"]
    ordering = ["-data_criacao"]


@admin.register(Carrinho)
class CarrinhoAdmin(admin.ModelAdmin):
    list_display = ["id", "usuario", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["usuario__nome", "usuario__email"]
    ordering = ["-data_criacao"]
    inlines = [CarrinhoItemInline, CarrinhoDescontoInline, CarrinhoHistoricoInline]


@admin.register(CarrinhoItem)
class CarrinhoItemAdmin(admin.ModelAdmin):
    list_display = ["carrinho", "produto", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["carrinho__id", "carrinho__usuario__nome"]
    ordering = ["-data_criacao"]


@admin.register(CarrinhoItemDesconto)
class CarrinhoItemDescontoAdmin(admin.ModelAdmin):
    list_display = ["carrinho_item", "valor", "data_criacao"]
    search_fields = ["carrinho_item__carrinho__id"]
    ordering = ["-data_criacao"]


@admin.register(CarrinhoItemAcrescimo)
class CarrinhoItemAcrescimoAdmin(admin.ModelAdmin):
    list_display = ["carrinho_item", "valor", "data_criacao"]
    search_fields = ["carrinho_item__carrinho__id"]
    ordering = ["-data_criacao"]


@admin.register(CarrinhoDesconto)
class CarrinhoDescontoAdmin(admin.ModelAdmin):
    list_display = ["carrinho", "origem", "valor", "data_criacao"]
    search_fields = ["carrinho__id", "cupom__codigo", "promocao__nome"]
    ordering = ["-data_criacao"]


@admin.register(CarrinhoHistorico)
class CarrinhoHistoricoAdmin(HistoricoReadOnlyMixin, admin.ModelAdmin):
    list_display = ["carrinho", "status_anterior", "status_novo", "data_criacao"]
    search_fields = ["carrinho__id"]
    ordering = ["-data_criacao"]
