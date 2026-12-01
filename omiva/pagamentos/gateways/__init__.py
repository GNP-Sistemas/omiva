from django.conf import settings
from django.utils.module_loading import import_string

from omiva.pagamentos.gateways.base import CobrancaConcluida
from omiva.pagamentos.gateways.base import CobrancaCriada
from omiva.pagamentos.gateways.base import CobrancaFalhou
from omiva.pagamentos.gateways.base import ConsultaFalhou
from omiva.pagamentos.gateways.base import EstornoFalhou
from omiva.pagamentos.gateways.base import EventoWebhook
from omiva.pagamentos.gateways.base import PagamentoGateway
from omiva.pagamentos.gateways.base import SituacaoCobranca
from omiva.pagamentos.gateways.base import ValorCobrado
from omiva.pagamentos.gateways.base import WebhookInvalido

__all__ = [
    "CobrancaConcluida",
    "CobrancaCriada",
    "CobrancaFalhou",
    "ConsultaFalhou",
    "EstornoFalhou",
    "EventoWebhook",
    "PagamentoGateway",
    "SituacaoCobranca",
    "ValorCobrado",
    "WebhookInvalido",
    "obter_gateway",
]

# Registro de provedores disponíveis (chave = `PagamentoGateway.provedor`,
# gravada em `Pagamento.provedor`). Adicionar um novo provedor (Pagar.me,
# Mercado Pago, ...) é: implementar uma subclasse de PagamentoGateway e
# adicionar uma entrada aqui. Vazio até o primeiro adaptador (#6/#8).
GATEWAYS: dict[str, str] = {}


def obter_gateway(provedor: str | None = None) -> PagamentoGateway:
    """Instancia o gateway do provedor informado (ou o padrão configurado
    em settings.PAGAMENTOS_GATEWAY_PADRAO).

    O import da classe é feito sob demanda (import_string) para que o SDK
    de um provedor não instalado/configurado não quebre o carregamento do
    app inteiro.
    """
    provedor = provedor or settings.PAGAMENTOS_GATEWAY_PADRAO
    try:
        caminho_classe = GATEWAYS[provedor]
    except KeyError:
        msg = f"Provedor de pagamento desconhecido: {provedor!r}."
        raise ValueError(msg) from None

    classe_gateway = import_string(caminho_classe)
    return classe_gateway()
