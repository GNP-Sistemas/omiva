from django.urls import path

from gnp_lms.pagamentos.views import PagamentoIniciarView
from gnp_lms.pagamentos.views import PagamentoRetornoView
from gnp_lms.pagamentos.views import PagamentoWebhookView
from gnp_lms.pagamentos.views import PedidoStatusPagamentoView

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
