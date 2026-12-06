import logging

from django.conf import settings
from django.utils.module_loading import import_string

from omiva.pagamentos.gateways.base import Assunto
from omiva.pagamentos.gateways.base import Capacidades
from omiva.pagamentos.gateways.base import CobrancaConcluida
from omiva.pagamentos.gateways.base import CobrancaCriada
from omiva.pagamentos.gateways.base import CobrancaFalhou
from omiva.pagamentos.gateways.base import Comprador
from omiva.pagamentos.gateways.base import ConfigCheckout
from omiva.pagamentos.gateways.base import ConsultaFalhou
from omiva.pagamentos.gateways.base import EstornoFalhou
from omiva.pagamentos.gateways.base import EstornoInformado
from omiva.pagamentos.gateways.base import EventoWebhook
from omiva.pagamentos.gateways.base import Meio
from omiva.pagamentos.gateways.base import PagamentoGateway
from omiva.pagamentos.gateways.base import Papel
from omiva.pagamentos.gateways.base import ParteRateio
from omiva.pagamentos.gateways.base import Recebedor
from omiva.pagamentos.gateways.base import RecebedorFalhou
from omiva.pagamentos.gateways.base import RepasseCriado
from omiva.pagamentos.gateways.base import RepasseFalhou
from omiva.pagamentos.gateways.base import Saldo
from omiva.pagamentos.gateways.base import SituacaoCobranca
from omiva.pagamentos.gateways.base import SituacaoRecebedor
from omiva.pagamentos.gateways.base import StatusRepasse
from omiva.pagamentos.gateways.base import TipoCheckout
from omiva.pagamentos.gateways.base import ValorCobrado
from omiva.pagamentos.gateways.base import WebhookInvalido

__all__ = [
    "Assunto",
    "Capacidades",
    "CobrancaConcluida",
    "CobrancaCriada",
    "CobrancaFalhou",
    "Comprador",
    "ConfigCheckout",
    "ConsultaFalhou",
    "EstornoFalhou",
    "EstornoInformado",
    "EventoWebhook",
    "Meio",
    "PagamentoGateway",
    "Papel",
    "ParteRateio",
    "Recebedor",
    "RecebedorFalhou",
    "RepasseCriado",
    "RepasseFalhou",
    "Saldo",
    "SituacaoCobranca",
    "SituacaoRecebedor",
    "StatusRepasse",
    "TipoCheckout",
    "ValorCobrado",
    "WebhookInvalido",
    "classe_gateway",
    "gateways_disponiveis",
    "obter_gateway",
    "provedor_padrao",
]

logger = logging.getLogger(__name__)

# Chave do GatewayFalso no registro (ver gateways/falso.py).
PROVEDOR_FALSO = "falso"

# Registro de provedores disponíveis (chave = `PagamentoGateway.provedor`,
# gravada em `Pagamento.provedor`). Adicionar um novo provedor (Pagar.me,
# Mercado Pago, ...) é: implementar uma subclasse de PagamentoGateway,
# adicionar uma entrada aqui e escolhê-lo no painel (docs/gateways.rst).
GATEWAYS: dict[str, str] = {}

# O GatewayFalso só existe no ambiente local e nos testes
# (config/settings/local.py e test.py); pagamentos.E003 recusa o boot se ele
# estiver registrado com DEBUG=False.
if getattr(settings, "PAGAMENTOS_GATEWAY_FALSO", False):
    GATEWAYS[PROVEDOR_FALSO] = "omiva.pagamentos.gateways.falso.GatewayFalso"


def classe_gateway(provedor: str) -> type[PagamentoGateway]:
    """Classe do adaptador registrado como `provedor`.

    O import é feito sob demanda (import_string) para que o SDK de um
    provedor não instalado/configurado não quebre o carregamento do app.

    Raises:
        ValueError: `provedor` não está registrado.
    """
    try:
        caminho_classe = GATEWAYS[provedor]
    except KeyError:
        msg = f"Provedor de pagamento desconhecido: {provedor!r}."
        raise ValueError(msg) from None
    return import_string(caminho_classe)


def provedor_padrao() -> str:
    """Provedor das vendas novas, escolhido pela equipe no painel
    (ConfiguracaoPagamentos.gateway_padrao). Vazio se nenhum foi escolhido
    ou se o escolhido saiu do registro: aí nada fica à venda."""
    # Import tardio: core.models não depende de pagamentos, mas este módulo
    # é importado por pagamentos.models, antes de os apps estarem prontos.
    from omiva.core.models import ConfiguracaoPagamentos

    provedor = ConfiguracaoPagamentos.carregar().gateway_padrao
    if provedor and provedor not in GATEWAYS:
        logger.error(
            "Gateway padrão %r escolhido no painel não está registrado em "
            "GATEWAYS: nenhuma venda nova é possível até escolher outro.",
            provedor,
        )
        return ""
    return provedor


def obter_gateway(provedor: str | None = None) -> PagamentoGateway:
    """Instancia o gateway do provedor informado, ou o padrão escolhido no
    painel (`provedor_padrao`).

    Raises:
        ValueError: o provedor não está registrado (ou nenhum padrão foi
            escolhido).
    """
    return classe_gateway(provedor or provedor_padrao())()


def gateways_disponiveis() -> dict[str, type[PagamentoGateway]]:
    """Provedores que podem ser o gateway padrão: registrados, com as
    capacidades obrigatórias e sem configuração pendente."""
    disponiveis = {}
    for provedor in GATEWAYS:
        classe = classe_gateway(provedor)
        if not classe.capacidades.faltas_obrigatorias() and not (
            classe.configuracao_pendente()
        ):
            disponiveis[provedor] = classe
    return disponiveis
