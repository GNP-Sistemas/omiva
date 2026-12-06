from django.urls import path

from omiva.vendas.views import PedidoAcessarView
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
    path(
        "pedidos/acessar/<str:token>/",
        PedidoAcessarView.as_view(),
        name="pedido_acessar",
    ),
]
