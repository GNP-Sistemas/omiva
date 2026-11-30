from django.urls import path

from omiva.vendas.views import CupomAtualizarView
from omiva.vendas.views import CupomCriarView
from omiva.vendas.views import CupomExcluirView
from omiva.vendas.views import CupomListarAdminView
from omiva.vendas.views import PedidoDetalharView
from omiva.vendas.views import PedidoUsuarioListarView

app_name = "vendas"
urlpatterns = [
    path(
        "pedidos/meus-pedidos/",
        PedidoUsuarioListarView.as_view(),
        name="pedido_usuario_listar",
    ),
    path("pedidos/<int:pk>/", PedidoDetalharView.as_view(), name="pedido_detalhar"),
    path("cupons/listar/", CupomListarAdminView.as_view(), name="cupom_listar_admin"),
    path("cupons/criar/", CupomCriarView.as_view(), name="cupom_criar"),
    path(
        "cupons/<int:pk>/editar/", CupomAtualizarView.as_view(), name="cupom_atualizar"
    ),
    path("cupons/<int:pk>/excluir/", CupomExcluirView.as_view(), name="cupom_excluir"),
]
