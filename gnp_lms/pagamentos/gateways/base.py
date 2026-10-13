from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from django.http import HttpRequest

    from gnp_lms.pagamentos.models import Pagamento


class WebhookInvalido(Exception):
    """Levantada quando um webhook não pode ser validado ou interpretado
    (assinatura inválida, payload malformado, etc.). As views do app
    pagamentos só conhecem esta exceção, nunca as exceções específicas
    do SDK de cada provedor.
    """


class CobrancaFalhou(Exception):
    """Levantada quando o provedor não consegue criar a cobrança (erro de
    rede, autenticação, requisição inválida, rate limit, etc.). As views do
    app pagamentos só conhecem esta exceção, nunca as exceções específicas
    do SDK de cada provedor.
    """


class EstornoFalhou(Exception):
    """Levantada quando o provedor não consegue criar o estorno (erro de
    rede, autenticação, cobrança já estornada, etc.). O admin só conhece
    esta exceção, nunca as exceções específicas do SDK de cada provedor.
    """


class CobrancaConcluida(Exception):
    """Levantada por `PagamentoGateway.recuperar_cobranca` quando o cliente
    já concluiu a cobrança no provedor: pagou, ou escolheu um meio
    assíncrono (boleto/pix) que aguarda compensação. A cobrança não pode
    ser retomada nem substituída por outra — o Pagamento não deve ser
    cancelado, ou a aprovação que chegar depois seria perdida e o cliente
    poderia pagar duas vezes (issue #197).
    """


class ConsultaFalhou(Exception):
    """Levantada quando o provedor não consegue responder a uma consulta de
    status (erro de rede, autenticação, rate limit, etc.). A reconciliação
    trata isso por linha: loga e segue para o próximo pagamento.
    """


@dataclass(frozen=True)
class CobrancaCriada:
    """Resultado de `PagamentoGateway.criar_cobranca`.

    Attributes:
        id_externo (str): Identificador da cobrança no provedor.
        client_secret (str | None): Segredo usado pelo front-end para
            confirmar o pagamento diretamente com o provedor (ex.: Stripe
            Checkout Session em ui_mode="elements"). Ausente em provedores
            que usam redirecionamento.
        url_pagamento (str | None): URL para redirecionar o usuário para
            concluir o pagamento. Ausente em provedores que usam client_secret.
    """

    id_externo: str
    client_secret: str | None = None
    url_pagamento: str | None = None


@dataclass(frozen=True)
class ValorCobrado:
    """O que o provedor diz ter cobrado numa cobrança, para conferir com o
    Pagamento antes de aprová-lo (ver pagamentos.services.conferir_aprovacao).

    Attributes:
        centavos (int | None): Valor total cobrado, em centavos (Stripe:
            `amount_total` da Checkout Session). None se o provedor não
            informou.
        moeda (str): Código ISO da moeda (Stripe: `currency`, minúsculo).
        metadata (dict): Metadata da cobrança, como enviado em
            `criar_cobranca` (`pagamento_id` e `pedido_id`, como strings).
    """

    centavos: int | None
    moeda: str
    metadata: dict


@dataclass(frozen=True)
class SituacaoCobranca:
    """Resultado de `PagamentoGateway.consultar_status`.

    Attributes:
        status (str): Um dos valores de `Pagamento.Status`.
        cobrado (ValorCobrado): O que o provedor diz ter cobrado.
        concluida (bool): O cliente já concluiu a cobrança no provedor —
            pagou, ou aguarda a compensação de um meio assíncrono
            (boleto/pix). Com `status` PENDENTE, significa "pagamento em
            processamento": não há o que retomar nem motivo para cobrar de
            novo.
    """

    status: str
    cobrado: ValorCobrado
    concluida: bool = False


@dataclass(frozen=True)
class EventoWebhook:
    """Evento normalizado extraído do webhook de um provedor.

    Attributes:
        id_externo (str): Identificador da cobrança no provedor. Usado para
            localizar o Pagamento quando o evento é sobre a própria cobrança
            (ex.: checkout session). Vazio quando `pagamento_id` é usado no
            lugar (ex.: eventos de estorno/disputa, que chegam sobre o
            Charge/Dispute da Stripe, não sobre a checkout session).
        pagamento_id (int | None): Pk do Pagamento, quando o gateway consegue
            resolvê-lo diretamente (ex.: via metadata) em vez de por
            `id_externo`. Tem prioridade sobre `id_externo` quando presente.
        status (str): Um dos valores de `Pagamento.Status`.
        tipo_evento (str): Tipo bruto do evento, conforme o provedor.
        payload (dict): Payload bruto do evento, para auditoria (PagamentoEvento).
        ignorar (bool): Quando True, o evento não corresponde a um Pagamento
            (ex.: tipo de evento que este gateway não processa) e a view deve
            responder 200 sem tentar localizar/atualizar nenhum Pagamento.
        id_evento_externo (str): Identificador único do evento no provedor
            (ex.: `evt_...` na Stripe). Usado para reconhecer reentregas do
            mesmo evento e não processá-las duas vezes. Vazio se o provedor
            não fornece um id por evento.
        id_transacao_externo (str): Identificador da transação cobrada no
            provedor (ex.: PaymentIntent `pi_...` na Stripe), quando o evento
            o traz. Gravado em `Pagamento.id_transacao_externo` para que o
            estorno pelo app seja possível depois. Num evento localizado por
            `pagamento_id` (estorno/disputa), é a prova de que o evento é
            deste Pagamento (ver `services.conferir_transacao`). Vazio se o
            evento não o informa.
        cobrado (ValorCobrado | None): O que o provedor diz ter cobrado,
            quando o evento é sobre a própria cobrança (ex.: checkout
            session). None nos demais (estorno/disputa) — e, sem ele, um
            Pagamento PENDENTE nunca é aprovado.
    """

    id_externo: str
    status: str
    tipo_evento: str
    payload: dict
    pagamento_id: int | None = None
    ignorar: bool = False
    id_evento_externo: str = ""
    id_transacao_externo: str = ""
    cobrado: ValorCobrado | None = None


class PagamentoGateway(ABC):
    """Interface que qualquer provedor de pagamento (Stripe, Pagar.me,
    Mercado Pago, ...) precisa implementar.

    O resto do app pagamentos (views, models) depende apenas desta
    interface — nunca de um SDK de provedor específico — para que trocar
    de provedor seja uma questão de implementar uma nova subclasse e
    registrá-la em `gnp_lms.pagamentos.gateways.GATEWAYS`.
    """

    provedor: str  # deve bater com um valor de Pagamento.Provedor

    @abstractmethod
    def criar_cobranca(
        self, pagamento: "Pagamento", return_url: str, *, expira_em: "datetime"
    ) -> CobrancaCriada:
        """Cria a cobrança no provedor para o Pagamento informado.

        Args:
            pagamento: Pagamento a cobrar.
            return_url: URL para onde o provedor deve redirecionar o usuário
                após a tentativa de pagamento (ex.: após 3D Secure, ou ao
                confirmar um Payment Element embutido).
            expira_em: Fim do prazo de pagamento do pedido. A cobrança não
                deve continuar pagável depois disso; o provedor ajusta aos
                próprios limites de validade, documentando a tolerância.
        """

    @abstractmethod
    def recuperar_cobranca(self, pagamento: "Pagamento") -> CobrancaCriada | None:
        """Tenta reaproveitar a cobrança já criada no provedor para este
        Pagamento (`pagamento.id_externo`).

        Devolve uma `CobrancaCriada` se a cobrança ainda estiver aberta e
        puder ser retomada pelo usuário (mesmo client_secret/url); `None` se
        ela não pode mais ser paga (expirou, ou estava aberta mas não pôde
        ser reaproveitada) — nesse caso o provedor deve garantir que ela não
        fique aberta em paralelo a uma nova (ex.: expirando-a), para que
        nunca haja duas cobranças pagáveis para o mesmo pedido.

        Deve levantar `CobrancaConcluida` se o cliente já concluiu a
        cobrança (paga ou aguardando boleto/pix): `None` levaria a view a
        cancelar o Pagamento e abrir outra cobrança.

        Deve levantar `CobrancaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def consultar_status(self, pagamento: "Pagamento") -> SituacaoCobranca:
        """Consulta ativamente no provedor a situação da cobrança deste
        Pagamento (`pagamento.id_externo`) e devolve o `Pagamento.Status`
        correspondente junto com o que foi cobrado. Usado pela reconciliação
        periódica quando o webhook não chegou (endpoint fora do ar, segredo
        errado, evento desabilitado).

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def consultar_id_transacao(self, pagamento: "Pagamento") -> str:
        """Consulta no provedor o identificador da transação cobrada para
        este Pagamento (`pagamento.id_externo`) — na Stripe, o PaymentIntent
        da Checkout Session — e o devolve; string vazia se a cobrança ainda
        não gerou transação. Usado para preencher
        `Pagamento.id_transacao_externo` quando o webhook não o trouxe
        (reconciliação e pagamentos anteriores a esse campo).

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def estornar(self, pagamento: "Pagamento") -> str:
        """Solicita ao provedor o estorno total da transação deste Pagamento
        (`pagamento.id_transacao_externo`) e devolve o identificador do
        estorno no provedor.

        Só solicita: o status do Pagamento continua sendo decidido pelos
        webhooks de estorno do provedor (fonte da verdade). A chamada deve
        ser idempotente por Pagamento, para que repetir a ação não gere um
        segundo estorno.

        Deve levantar `EstornoFalhou` se o provedor recusar/falhar.
        """

    @abstractmethod
    def consultar_estorno_disputa(self, pagamento: "Pagamento") -> str:
        """Consulta ativamente no provedor o estado mais recente de
        estorno/disputa de um Pagamento APROVADO ou EM_DISPUTA (pelo
        `pagamento.id_transacao_externo`) e devolve o `Pagamento.Status`
        correspondente. Usado pela reconciliação periódica para pegar um
        estorno ou disputa cujo webhook nunca chegou (ver
        pagamentos.services.reconciliar_estornos_disputas).

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def eventos_nao_entregues(
        self, *, desde: "datetime", limite: int = 200
    ) -> list[EventoWebhook]:
        """Busca no provedor eventos de estorno/disputa que ele não
        conseguiu entregar por webhook, criados desde `desde`, normalizados
        como se tivessem chegado pelo webhook (mesmo `EventoWebhook` de
        `processar_webhook`). Complementa `consultar_estorno_disputa`: mais
        barato (uma consulta em lote em vez de uma por Pagamento), mas
        tipicamente limitado a uma janela bem menor pelo próprio provedor —
        não substitui a janela de chargeback completa (ver
        pagamentos.services.reconciliar_eventos_nao_entregues).

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def processar_webhook(self, request: "HttpRequest") -> EventoWebhook:
        """Valida a assinatura e normaliza o payload de um webhook recebido.

        Deve levantar `WebhookInvalido` se a assinatura/payload não forem
        válidos.
        """
