from django.conf import settings
from django.urls import path

from omiva.pagamentos.views import PagamentoIniciarView
from omiva.pagamentos.views import PagamentoRetornoView
from omiva.pagamentos.views import PagamentoWebhookView
from omiva.pagamentos.views import PedidoStatusPagamentoView
from omiva.pagamentos.views_reembolso import PedidoReembolsoView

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
        "pedidos/<int:pedido_pk>/reembolso/",
        PedidoReembolsoView.as_view(),
        name="pedido_reembolso",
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

# Simulação do GatewayFalso: só onde ele é registrado (local e testes).
if settings.PAGAMENTOS_GATEWAY_FALSO:
    from omiva.pagamentos.views_falso import GatewayFalsoCobrancaView
    from omiva.pagamentos.views_falso import GatewayFalsoRecebedorView

    urlpatterns += [
        path(
            "gateway-falso/cobrancas/<int:pagamento_pk>/",
            GatewayFalsoCobrancaView.as_view(),
            name="gateway_falso_cobranca",
        ),
        path(
            "gateway-falso/recebedores/<str:id_recebedor>/",
            GatewayFalsoRecebedorView.as_view(),
            name="gateway_falso_recebedor",
        ),
    ]
