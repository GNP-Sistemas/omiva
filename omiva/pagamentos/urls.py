from django.urls import path

from omiva.pagamentos.views import PagamentoIniciarView
from omiva.pagamentos.views import PagamentoRetornoView
from omiva.pagamentos.views import PagamentoWebhookView
from omiva.pagamentos.views import PedidoStatusPagamentoView

app_name = "pagamentos"
urlpatterns = [
    path(
        "pedidos/<int:pedido_pk>/iniciar/",
        PagamentoIniciarView.as_view(),
        name="pagamento_iniciar",
    ),
    path(
        "pedidos/<int:pedido_pk>/status/",
        PedidoStatusPagamentoView.as_view(),
        name="pedido_status",
    ),
    path(
        "<int:pagamento_pk>/retorno/",
        PagamentoRetornoView.as_view(),
        name="pagamento_retorno",
    ),
    path(
        "webhook/<str:provedor>/",
        PagamentoWebhookView.as_view(),
        name="pagamento_webhook",
    ),
]
