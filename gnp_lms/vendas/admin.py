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


class ProdutoDisplayMixin:
    @admin.display(description="Produto")
    def produto(self, obj):
        return obj.modulo or obj.arquivo or obj.combo


class DescontoDisplayMixin:
    @admin.display(description="Desconto")
    def desconto(self, obj):
        return obj.cupom or obj.promocao


class HistoricoReadOnlyMixin:
    """Historico é gerado pela aplicação a partir de transições de status;
    não deve ser criado nem editado manualmente pelo admin.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class PedidoItemInline(admin.TabularInline):
    model = PedidoItem
    extra = 0


class PedidoDescontoInline(admin.TabularInline):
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
class PromocaoItemAdmin(ProdutoDisplayMixin, admin.ModelAdmin):
    list_display = ["promocao", "produto", "data_criacao"]
    search_fields = ["promocao__nome"]
    ordering = ["-data_criacao"]


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = ["id", "usuario", "carrinho", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["usuario__nome", "usuario__email"]
    ordering = ["-data_criacao"]
    inlines = [PedidoItemInline, PedidoDescontoInline, PedidoHistoricoInline]


@admin.register(PedidoItem)
class PedidoItemAdmin(ProdutoDisplayMixin, admin.ModelAdmin):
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
class PedidoDescontoAdmin(DescontoDisplayMixin, admin.ModelAdmin):
    list_display = ["pedido", "desconto", "valor", "data_criacao"]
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
class CarrinhoItemAdmin(ProdutoDisplayMixin, admin.ModelAdmin):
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
class CarrinhoDescontoAdmin(DescontoDisplayMixin, admin.ModelAdmin):
    list_display = ["carrinho", "desconto", "valor", "data_criacao"]
    search_fields = ["carrinho__id", "cupom__codigo", "promocao__nome"]
    ordering = ["-data_criacao"]


@admin.register(CarrinhoHistorico)
class CarrinhoHistoricoAdmin(HistoricoReadOnlyMixin, admin.ModelAdmin):
    list_display = ["carrinho", "status_anterior", "status_novo", "data_criacao"]
    search_fields = ["carrinho__id"]
    ordering = ["-data_criacao"]
