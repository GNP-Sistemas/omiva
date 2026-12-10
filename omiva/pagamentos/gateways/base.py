"""Interface que todo gateway de pagamento implementa.

O resto do sistema (views, services, o app `financeiro`) só conhece o que
está aqui: tipos normalizados, exceções e a classe abstrata
`PagamentoGateway`. Nada fora de um adaptador importa o SDK de um provedor.
Como escrever um adaptador novo: docs/gateways.rst.
"""

from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import ClassVar

from django.db import models

if TYPE_CHECKING:
    from datetime import datetime

    from django.http import HttpRequest

    from omiva.pagamentos.models import Pagamento
    from omiva.usuarios.models import Usuario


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
    """Levantada quando o provedor não consegue responder a uma consulta
    (status de cobrança, recebedor, saldo; erro de rede, autenticação, rate
    limit, etc.). A reconciliação trata isso por linha: loga e segue.
    """


class RecebedorFalhou(Exception):
    """Levantada quando o provedor não consegue criar o recebedor ou gerar
    o link de verificação de identidade."""


class RepasseFalhou(Exception):
    """Levantada quando o provedor recusa ou não consegue criar o repasse
    (transferência do saldo do recebedor para a conta bancária dele)."""


class Meio(models.TextChoices):
    """Meio de pagamento escolhido pelo comprador. O boleto está declarado
    para os adaptadores, mas o checkout do MVP só oferece Pix e cartão
    (`MEIOS_DO_CHECKOUT`)."""

    PIX = "pix", "Pix"
    CARTAO = "cartao", "Cartão de crédito"
    BOLETO = "boleto", "Boleto"


# Meios que o checkout oferece hoje, na ordem em que aparecem.
MEIOS_DO_CHECKOUT = (Meio.PIX, Meio.CARTAO)


class TipoCheckout(models.TextChoices):
    """Como o comprador conclui o pagamento de um meio, segundo o adaptador
    (ver `PagamentoGateway.config_checkout`). Cada tipo tem um template
    genérico em templates/pagamentos/, sem nada do provedor."""

    # O provedor hospeda a página de pagamento: a view redireciona para
    # `CobrancaCriada.url_pagamento`.
    REDIRECIONAMENTO = "redirecionamento", "Página do provedor"
    # A Omiva mostra o QR Code e o "copia e cola" devolvidos pelo provedor.
    PIX = "pix", "QR Code de Pix"
    # Formulário de cartão da Omiva; o JS do provedor tokeniza o cartão no
    # navegador e só o token chega ao servidor.
    CARTAO = "cartao", "Formulário de cartão"


class SituacaoRecebedor(models.TextChoices):
    """Situação normalizada do cadastro do recebedor no provedor."""

    PENDENTE = "pendente", "Em verificação"
    ATIVA = "ativa", "Ativa"
    RECUSADA = "recusada", "Recusada"


class StatusRepasse(models.TextChoices):
    """Status normalizado de um repasse no provedor."""

    PENDENTE = "pendente", "Em processamento"
    CONCLUIDO = "concluido", "Concluído"
    FALHOU = "falhou", "Falhou"


class Papel(models.TextChoices):
    """Quem recebe uma parte do rateio."""

    PLATAFORMA = "plataforma", "Plataforma"
    PRODUTOR = "produtor", "Produtor"
    AFILIADO = "afiliado", "Afiliado"


class Assunto(models.TextChoices):
    """Sobre o que é um evento de webhook."""

    COBRANCA = "cobranca", "Cobrança"
    RECEBEDOR = "recebedor", "Recebedor"
    REPASSE = "repasse", "Repasse"


@dataclass(frozen=True)
class Capacidades:
    """O que um provedor sabe fazer, declarado pelo adaptador.

    Attributes:
        split_n_recebedores (bool): Divide uma cobrança entre vários
            recebedores (plataforma, produtor e afiliado). Obrigatório.
        repasse_controlado (bool): A plataforma decide quando o saldo do
            recebedor é transferido (o provedor não transfere sozinho).
            Obrigatório: a garantia depende disso.
        meios (frozenset[str]): Meios aceitos (valores de `Meio`).
        parcelas_max (int): Maior número de parcelas no cartão.
        estorno_parcial (bool): Aceita estornar parte do valor.
        valor_minimo_centavos (int): Menor valor que o provedor cobra.
    """

    split_n_recebedores: bool
    repasse_controlado: bool
    meios: frozenset[str]
    parcelas_max: int = 1
    estorno_parcial: bool = False
    valor_minimo_centavos: int = 0

    def faltas_obrigatorias(self) -> list[str]:
        """Capacidades obrigatórias que este provedor não tem: um gateway
        assim é recusado no boot (pagamentos.E002) e no painel."""
        faltas = []
        if not self.split_n_recebedores:
            faltas.append("split com vários recebedores")
        if not self.repasse_controlado:
            faltas.append("repasse controlado pela plataforma")
        return faltas


@dataclass(frozen=True)
class ParteRateio:
    """Uma parte do rateio de uma cobrança, já em centavos, que o adaptador
    traduz para o split do provedor.

    Attributes:
        papel (str): Valor de `Papel`.
        id_recebedor (str): Recebedor no provedor. Vazio na parte da
            plataforma, que fica na conta principal.
        centavos (int): Quanto desta cobrança é desta parte.
        paga_taxas (bool): Esta parte paga as taxas do provedor (só a da
            plataforma, que as cobre de dentro da taxa dela).
        responde_chargeback (bool): Esta parte é debitada, na proporção
            dela, numa contestação perdida.
    """

    papel: str
    id_recebedor: str
    centavos: int
    paga_taxas: bool = False
    responde_chargeback: bool = True


@dataclass(frozen=True)
class Comprador:
    """Quem paga a cobrança, com os dados que o checkout coletou e gravou
    no Pedido. O adaptador os traduz para o cliente do provedor (que os
    exige para o Pix, o antifraude do cartão e a nota do pagamento).

    Attributes:
        nome (str): Nome completo.
        email (str): E-mail, em minúsculas.
        documento (str): CPF, só dígitos.
        telefone (str): Celular com DDD, só dígitos (10 ou 11).
    """

    nome: str
    email: str
    documento: str
    telefone: str


@dataclass(frozen=True)
class ConfigCheckout:
    """Como a página de pagamento de um meio é montada (ver `TipoCheckout`).

    Attributes:
        tipo (str): Valor de `TipoCheckout`.
        origens_csp (dict[str, tuple[str, ...]]): Origens que a página
            precisa somar à CSP, por diretiva (ex.: {"script-src":
            ("https://js.provedor.com",)}). Só as páginas de pagamento
            recebem a política estendida.
        scripts (tuple[str, ...]): JS carregados na página, em ordem: URL
            absoluta do provedor (cuja origem precisa estar em
            `origens_csp`) ou caminho de arquivo estático da Omiva. No
            cartão, eles tokenizam o formulário `[data-checkout-cartao]`
            (ver docs/gateways.rst).
        chave_publica (str): Chave pública que o JS de tokenização usa.
            Pública por definição: vai para o HTML num atributo `data-*`.
    """

    tipo: str
    origens_csp: dict[str, tuple[str, ...]] = field(default_factory=dict)
    scripts: tuple[str, ...] = ()
    chave_publica: str = ""


@dataclass(frozen=True)
class CobrancaCriada:
    """Resultado de `PagamentoGateway.criar_cobranca`.

    Attributes:
        id_externo (str): Identificador da cobrança no provedor.
        url_pagamento (str | None): URL para redirecionar o usuário para
            concluir o pagamento (página do provedor, autenticação 3D
            Secure). Ausente quando não há para onde redirecionar.
        pix_copia_e_cola (str | None): Código "copia e cola" do Pix.
        pix_qr_code (str | None): Imagem do QR Code do Pix (URL ou data
            URI), quando o provedor a fornece.
        url_simulacao (str | None): Página para simular o pagamento; só
            gateways de desenvolvimento a preenchem.
    """

    id_externo: str
    url_pagamento: str | None = None
    pix_copia_e_cola: str | None = None
    pix_qr_code: str | None = None
    url_simulacao: str | None = None


@dataclass(frozen=True)
class ValorCobrado:
    """O que o provedor diz ter cobrado numa cobrança, para conferir com o
    Pagamento antes de aprová-lo (ver pagamentos.services.conferir_aprovacao).

    Attributes:
        centavos (int | None): Valor total cobrado, em centavos. None se o
            provedor não informou.
        moeda (str): Código ISO da moeda, em minúsculas.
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
class EstornoInformado:
    """Um estorno que o provedor confirmou, como veio num evento.

    Attributes:
        id_externo (str): Identificador do estorno no provedor.
        centavos (int): Valor estornado por este estorno (não o acumulado).
    """

    id_externo: str
    centavos: int


@dataclass(frozen=True)
class Recebedor:
    """Recebedor no provedor (cadastro do produtor ou afiliado: dados
    pessoais ou da empresa, conta bancária e verificação de identidade).

    Attributes:
        id_externo (str): Identificador do recebedor no provedor.
        situacao (str): Valor de `SituacaoRecebedor`.
    """

    id_externo: str
    situacao: str


@dataclass(frozen=True)
class Saldo:
    """Saldo de um recebedor no provedor, em centavos.

    Attributes:
        disponivel_centavos (int): Pode ser repassado agora.
        a_liberar_centavos (int): Recebido, aguardando liquidação.
    """

    disponivel_centavos: int
    a_liberar_centavos: int

    @property
    def total_centavos(self) -> int:
        return self.disponivel_centavos + self.a_liberar_centavos


@dataclass(frozen=True)
class RepasseCriado:
    """Resultado de `PagamentoGateway.criar_repasse`.

    Attributes:
        id_externo (str): Identificador do repasse no provedor.
        status (str): Valor de `StatusRepasse`.
    """

    id_externo: str
    status: str


@dataclass(frozen=True)
class EventoWebhook:
    """Evento normalizado extraído do webhook de um provedor.

    `assunto` diz o que o evento atualiza. Os campos de cobrança valem para
    `Assunto.COBRANCA`; `id_recebedor`/`situacao_recebedor` para
    `Assunto.RECEBEDOR`; `id_repasse`/`status_repasse` para
    `Assunto.REPASSE`.

    Attributes:
        id_externo (str): Identificador da cobrança no provedor. Usado para
            localizar o Pagamento quando o evento é sobre a própria cobrança
            (ex.: cobrança criada ou paga). Vazio quando `pagamento_id` é
            usado no lugar (ex.: eventos de estorno/disputa, que podem chegar
            sobre a transação e não sobre a cobrança).
        pagamento_id (int | None): Pk do Pagamento, quando o gateway consegue
            resolvê-lo diretamente (ex.: via metadata) em vez de por
            `id_externo`. Tem prioridade sobre `id_externo` quando presente.
        status (str): Um dos valores de `Pagamento.Status`. Num estorno
            parcial continua APROVADO, com o estorno em `estorno`.
        tipo_evento (str): Tipo bruto do evento, conforme o provedor.
        payload (dict): Payload bruto do evento, para auditoria (PagamentoEvento).
        ignorar (bool): Quando True, o evento não corresponde a nada que o
            sistema acompanhe e a view responde 200 sem processá-lo.
        id_evento_externo (str): Identificador único do evento no provedor
            Usado para reconhecer reentregas do
            mesmo evento e não processá-las duas vezes. Vazio se o provedor
            não fornece um id por evento.
        id_transacao_externo (str): Identificador da transação cobrada no
            provedor, quando o evento
            o traz. Gravado em `Pagamento.id_transacao_externo` para que o
            estorno pelo app seja possível depois. Num evento localizado por
            `pagamento_id` (estorno/disputa), é a prova de que o evento é
            deste Pagamento (ver `services.conferir_transacao`). Vazio se o
            evento não o informa.
        cobrado (ValorCobrado | None): O que o provedor diz ter cobrado,
            quando o evento é sobre a própria cobrança. None nos demais (estorno/disputa) — e, sem ele, um
            Pagamento PENDENTE nunca é aprovado.
        estorno (EstornoInformado | None): O estorno que este evento
            confirma, quando o provedor o identifica (parcial ou total).
        assunto (str): Valor de `Assunto`.
        id_recebedor (str): Recebedor do evento (`Assunto.RECEBEDOR`).
        situacao_recebedor (str): Valor de `SituacaoRecebedor`.
        id_repasse (str): Repasse do evento (`Assunto.REPASSE`).
        status_repasse (str): Valor de `StatusRepasse`.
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
    estorno: EstornoInformado | None = None
    assunto: str = Assunto.COBRANCA
    id_recebedor: str = ""
    situacao_recebedor: str = ""
    id_repasse: str = ""
    status_repasse: str = ""


class PagamentoGateway(ABC):
    """Interface que qualquer provedor de pagamento (Pagar.me, Mercado
    Pago, ...) precisa implementar.

    O resto do sistema depende apenas desta interface — nunca de um SDK de
    provedor específico — para que trocar de provedor seja implementar uma
    subclasse, registrá-la em `omiva.pagamentos.gateways.GATEWAYS` e
    escolhê-la no painel. Todo adaptador passa pela suíte de contrato
    (omiva/pagamentos/tests/contrato.py).

    Attributes:
        provedor (str): Chave do registro, gravada em `Pagamento.provedor`.
        nome (str): Nome exibido no painel.
        capacidades (Capacidades): O que o provedor sabe fazer.
    """

    provedor: ClassVar[str]
    nome: ClassVar[str]
    capacidades: ClassVar[Capacidades]

    @classmethod
    def configuracao_pendente(cls) -> list[str]:
        """Settings que faltam para este provedor funcionar (segredos no
        `.envs`). O painel só oferece como gateway padrão um provedor sem
        pendências. Não deve fazer chamada de rede."""
        return []

    # Cobrança
    # --------------------------------------------------------------------------

    @abstractmethod
    def config_checkout(self, meio: str) -> ConfigCheckout:
        """Como a página de pagamento do `meio` é montada: tipo de checkout,
        origens da CSP e o JS de tokenização do cartão."""

    @abstractmethod
    def criar_cobranca(
        self,
        pagamento: "Pagamento",
        return_url: str,
        *,
        expira_em: "datetime",
        rateio: list[ParteRateio],
        comprador: Comprador,
        token_cartao: str = "",
    ) -> CobrancaCriada:
        """Cria a cobrança no provedor para o Pagamento informado, com o
        meio e as parcelas gravados nele (`pagamento.meio`,
        `pagamento.parcelas`) e o valor total `pagamento.valor` (juros do
        parcelamento já incluídos).

        Args:
            pagamento: Pagamento a cobrar.
            return_url: URL para onde o provedor deve redirecionar o usuário
                após a tentativa de pagamento (ex.: após 3D Secure).
            expira_em: Fim do prazo de pagamento do pedido. A cobrança não
                deve continuar pagável depois disso; o provedor ajusta aos
                próprios limites de validade, documentando a tolerância.
            rateio: Partes da cobrança, somando `pagamento.valor` em
                centavos. O adaptador as traduz para o split do provedor.
            comprador: Quem paga (dados do checkout, gravados no Pedido).
            token_cartao: Token gerado pelo JS de tokenização (só cartão).
                Os dados do cartão nunca passam pelo servidor.

        A chamada deve ser idempotente por Pagamento
        (`services.chave_idempotencia(pagamento, "cobranca")`).
        """

    @abstractmethod
    def recuperar_cobranca(self, pagamento: "Pagamento") -> CobrancaCriada | None:
        """Tenta reaproveitar a cobrança já criada no provedor para este
        Pagamento (`pagamento.id_externo`).

        Devolve uma `CobrancaCriada` se a cobrança ainda estiver aberta e
        puder ser retomada pelo usuário; `None` se ela não pode mais ser
        paga (expirou, ou estava aberta mas não pôde ser reaproveitada) —
        nesse caso o provedor deve garantir que ela não fique aberta em
        paralelo a uma nova (ex.: expirando-a), para que nunca haja duas
        cobranças pagáveis para o mesmo pedido.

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
        este Pagamento (`pagamento.id_externo`) e o devolve; string vazia se
        a cobrança ainda não gerou transação. Usado para preencher
        `Pagamento.id_transacao_externo` quando o webhook não o trouxe.

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def prazos_liquidacao(
        self, meio: str, parcelas: int, aprovado_em: "datetime"
    ) -> list["datetime"]:
        """Quando o provedor libera o dinheiro de cada parcela de uma
        cobrança aprovada em `aprovado_em`: uma data por parcela (uma só no
        Pix e no boleto). O livro-razão usa o mais tarde entre isso e o fim
        da garantia como `liberado_em` de cada crédito."""

    @abstractmethod
    def estornar(
        self,
        pagamento: "Pagamento",
        *,
        centavos: int,
        rateio: list[ParteRateio],
        chave: str,
    ) -> str:
        """Solicita ao provedor o estorno de `centavos` da transação deste
        Pagamento (`pagamento.id_transacao_externo`), devolvido a cada
        recebedor conforme `rateio`, e devolve o identificador do estorno
        no provedor. `centavos` igual ao que falta estornar é o estorno
        total; menos que isso só é pedido a um provedor com
        `capacidades.estorno_parcial`.

        Só solicita: o status do Pagamento e o registro do estorno vêm dos
        webhooks do provedor (fonte da verdade). Deve ser idempotente por
        `chave`, para que repetir a ação não gere um segundo estorno.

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

    # Recebedores, saldo e repasse
    # --------------------------------------------------------------------------

    @abstractmethod
    def criar_recebedor(self, usuario: "Usuario", *, chave: str) -> Recebedor:
        """Cria o recebedor do usuário no provedor, com os dados cadastrais
        dele (`usuario.dados_cadastrais`) e, na pessoa física, o nome da
        conta (`usuario.nome_completo`, #30). Idempotente por `chave`.

        Deve levantar `RecebedorFalhou` se o provedor recusar/falhar.
        """

    @abstractmethod
    def link_verificacao(self, id_recebedor: str) -> str:
        """URL em que o recebedor conclui a verificação de identidade (KYC)
        no provedor.

        Deve levantar `RecebedorFalhou` se o provedor recusar/falhar.
        """

    @abstractmethod
    def consultar_recebedor(self, id_recebedor: str) -> Recebedor:
        """Situação atual do recebedor no provedor.

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def consultar_saldo(self, id_recebedor: str) -> Saldo:
        """Saldo do recebedor no provedor, para a conferência diária com o
        livro-razão.

        Deve levantar `ConsultaFalhou` se não conseguir consultar o provedor.
        """

    @abstractmethod
    def criar_repasse(
        self, id_recebedor: str, centavos: int, *, chave: str
    ) -> RepasseCriado:
        """Transfere `centavos` do saldo do recebedor para a conta bancária
        dele. Idempotente por `chave`.

        Deve levantar `RepasseFalhou` se o provedor recusar/falhar.
        """

    # Webhook
    # --------------------------------------------------------------------------

    @abstractmethod
    def processar_webhook(self, request: "HttpRequest") -> EventoWebhook:
        """Valida a assinatura e normaliza o payload de um webhook recebido.

        Deve levantar `WebhookInvalido` se a assinatura/payload não forem
        válidos.
        """
