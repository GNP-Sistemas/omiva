from django.urls import path

from gnp_lms.vendas.views import CarrinhoCupomAplicarView
from gnp_lms.vendas.views import CarrinhoDetalharView
from gnp_lms.vendas.views import CarrinhoItemAdicionarView
from gnp_lms.vendas.views import CarrinhoItemRemoverView
from gnp_lms.vendas.views import CupomAtualizarView
from gnp_lms.vendas.views import CupomCriarView
from gnp_lms.vendas.views import CupomExcluirView
from gnp_lms.vendas.views import CupomListarAdminView
from gnp_lms.vendas.views import PedidoAdminCriarView
from gnp_lms.vendas.views import PedidoCheckoutView
from gnp_lms.vendas.views import PedidoDetalharView
from gnp_lms.vendas.views import PedidoUsuarioListarView
from gnp_lms.vendas.views import PromocaoAtualizarView
from gnp_lms.vendas.views import PromocaoCriarView
from gnp_lms.vendas.views import PromocaoDetalharView
from gnp_lms.vendas.views import PromocaoExcluirView
from gnp_lms.vendas.views import PromocaoListarAdminView

app_name = "vendas"
urlpatterns = [
    path("carrinho/", CarrinhoDetalharView.as_view(), name="carrinho_detalhar"),
    path(
        "carrinho/itens/adicionar/",
        CarrinhoItemAdicionarView.as_view(),
        name="carrinho_item_adicionar",
    ),
    path(
        "carrinho/itens/<int:item_pk>/remover/",
        CarrinhoItemRemoverView.as_view(),
        name="carrinho_item_remover",
    ),
    path(
        "carrinho/cupom/aplicar/",
        CarrinhoCupomAplicarView.as_view(),
        name="carrinho_cupom_aplicar",
    ),
    path("carrinho/checkout/", PedidoCheckoutView.as_view(), name="pedido_checkout"),
    path(
        "pedidos/meus-pedidos/",
        PedidoUsuarioListarView.as_view(),
        name="pedido_usuario_listar",
    ),
    path(
        "pedidos/admin/criar/",
        PedidoAdminCriarView.as_view(),
        name="pedido_admin_criar",
    ),
    path("pedidos/<int:pk>/", PedidoDetalharView.as_view(), name="pedido_detalhar"),
    path("cupons/listar/", CupomListarAdminView.as_view(), name="cupom_listar_admin"),
    path("cupons/criar/", CupomCriarView.as_view(), name="cupom_criar"),
    path(
        "cupons/<int:pk>/editar/", CupomAtualizarView.as_view(), name="cupom_atualizar"
    ),
    path("cupons/<int:pk>/excluir/", CupomExcluirView.as_view(), name="cupom_excluir"),
    path(
        "promocoes/listar/",
        PromocaoListarAdminView.as_view(),
        name="promocao_listar_admin",
    ),
    path("promocoes/criar/", PromocaoCriarView.as_view(), name="promocao_criar"),
    path(
        "promocoes/<int:pk>/", PromocaoDetalharView.as_view(), name="promocao_detalhar"
    ),
    path(
        "promocoes/<int:pk>/editar/",
        PromocaoAtualizarView.as_view(),
        name="promocao_atualizar",
    ),
    path(
        "promocoes/<int:pk>/excluir/",
        PromocaoExcluirView.as_view(),
        name="promocao_excluir",
    ),
]
