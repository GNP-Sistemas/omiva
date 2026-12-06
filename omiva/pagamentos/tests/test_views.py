from __future__ import annotations

import logging
import threading
from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from omiva.conftest import PROVEDOR_TESTE
from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoPagamentos
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos.gateways import CobrancaConcluida
from omiva.pagamentos.gateways import CobrancaCriada
from omiva.pagamentos.gateways import CobrancaFalhou
from omiva.pagamentos.gateways import EventoWebhook
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.gateways import SituacaoCobranca
from omiva.pagamentos.gateways import WebhookInvalido
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.pagamentos.tests.factories import valor_cobrado_de
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoDesconto
from omiva.vendas.models import PedidoItem
from omiva.vendas.tests.factories import CupomFactory
from omiva.vendas.tests.factories import PedidoComItemFactory as PedidoFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status
URL_WEBHOOK = reverse(
    "pagamentos:pagamento_webhook", kwargs={"provedor": PROVEDOR_TESTE}
)


class GatewayFake(GatewayFalso):
    """Gateway de teste: o GatewayFalso com as respostas configuradas.
    Devolve o EventoWebhook, as CobrancaCriada e a SituacaoCobranca
    configuradas e registra as chamadas recebidas. `recuperar_concluida` faz
    recuperar_cobranca levantar CobrancaConcluida; `situacao` e
    `id_transacao` podem ser uma exceção a levantar."""

    provedor = PROVEDOR_TESTE

    def __init__(
        self,
        evento=None,
        *,
        invalido=False,
        cobranca=None,
        recuperada=None,
        criar_falha=False,
        recuperar_falha=False,
        recuperar_concluida=False,
        situacao=None,
        id_transacao="pi_consultado",
    ):
        super().__init__()
        self.evento = evento
        self.id_transacao = id_transacao
        self.invalido = invalido
        self.cobranca = cobranca or CobrancaCriada(
            id_externo="cs_nova", pix_copia_e_cola="pix_nova"
        )
        self.recuperada = recuperada
        self.criar_falha = criar_falha
        self.recuperar_falha = recuperar_falha
        self.recuperar_concluida = recuperar_concluida
        self.situacao = situacao
        self.criadas = []
        self.expiracoes = []
        self.rateios = []
        self.tokens = []
        self.compradores = []
        self.recuperadas = []

    def criar_cobranca(
        self, pagamento, return_url, *, expira_em, rateio, comprador, token_cartao=""
    ):
        self.criadas.append(pagamento)
        self.compradores.append(comprador)
        self.expiracoes.append(expira_em)
        self.rateios.append(rateio)
        self.tokens.append(token_cartao)
        if self.criar_falha:
            raise CobrancaFalhou
        return self.cobranca

    def recuperar_cobranca(self, pagamento):
        self.recuperadas.append(pagamento)
        if self.recuperar_falha:
            raise CobrancaFalhou
        if self.recuperar_concluida:
            raise CobrancaConcluida
        return self.recuperada

    def consultar_status(self, pagamento):
        if self.situacao is None:
            raise NotImplementedError
        if isinstance(self.situacao, Exception):
            raise self.situacao
        return self.situacao

    def consultar_id_transacao(self, pagamento):
        if isinstance(self.id_transacao, Exception):
            raise self.id_transacao
        return self.id_transacao

    def processar_webhook(self, request):
        if self.invalido:
            raise WebhookInvalido
        return self.evento


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _url_iniciar(pedido):
    return reverse("pagamentos:pagamento_iniciar", kwargs={"pedido_pk": pedido.pk})


def _post_iniciar(client, gateway, pedido):
    with patch("omiva.pagamentos.views.obter_gateway", return_value=gateway):
        return client.post(_url_iniciar(pedido))


class TestPagamentoIniciarView:
    def test_anonimo_sem_o_pedido_na_sessao_recebe_404(self, client):
        # Visitante só paga o pedido que fechou neste navegador (vendas.acesso).
        pedido = PedidoFactory(preco=Decimal("100.00"))

        response = client.post(_url_iniciar(pedido))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_pedido_de_outro_usuario_retorna_404(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(UsuarioFactory())

        response = _post_iniciar(client, GatewayFake(), pedido)

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not Pagamento.objects.exists()

    def test_primeiro_post_cria_pagamento_e_renderiza_checkout(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert "pagamentos/pagamento_checkout_pix.html" in [
            t.name for t in response.templates
        ]
        assert response.context["cobranca"].pix_copia_e_cola == "pix_nova"
        pagamento = Pagamento.objects.get()
        assert pagamento.status == Status.PENDENTE
        assert pagamento.id_externo == "cs_nova"
        assert pagamento.valor == Decimal("100.00")
        assert pagamento.meio == "pix"
        assert pagamento.parcelas == 1
        assert gateway.criadas == [pagamento]
        assert gateway.expiracoes == [pedido.prazo_pagamento]
        # Rateio de R$ 100 à vista: 9,9% + R$ 1,99 para a plataforma.
        assert [(p.papel, p.centavos) for p in gateway.rateios[0]] == [
            ("plataforma", 1189),
            ("produtor", 8811),
        ]
        assert pagamento.rateio.produtor_centavos == 8811

    def test_cobranca_com_url_redireciona_para_o_provedor(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            cobranca=CobrancaCriada(
                id_externo="cs_x", url_pagamento="https://provedor.teste/pagar/cs_x"
            )
        )

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "https://provedor.teste/pagar/cs_x"

    def test_sem_gateway_configurado_nao_cria_pagamento(self, client):
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert (
            "O pagamento pelo site ainda não está disponível: nenhum gateway de "
            "pagamento configurado." in _mensagens(response)
        )
        assert not Pagamento.objects.exists()
        assert gateway.criadas == []

    def test_pix_copia_e_cola_chega_ao_template_escapado(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            cobranca=CobrancaCriada(id_externo="cs_x", pix_copia_e_cola="s'\"<b>")
        )

        response = _post_iniciar(client, gateway, pedido)

        html = response.content.decode()
        assert 'value="s&#x27;&quot;&lt;b&gt;"' in html

    def test_pedido_ja_pago_nao_cria_pagamento(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        PagamentoFactory(pedido=pedido, status=Status.APROVADO)
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert "Este pedido já está pago." in _mensagens(response)
        assert pedido.pagamentos.count() == 1
        assert gateway.criadas == []

    def test_segundo_post_reutiliza_a_sessao_aberta(self, client):
        """Duplo clique/refresh/duas abas: uma única cobrança."""
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_nova", pix_copia_e_cola="pix")
        )

        primeira = _post_iniciar(client, gateway, pedido)
        segunda = _post_iniciar(client, gateway, pedido)

        assert primeira.status_code == segunda.status_code == HTTPStatus.OK
        assert segunda.context["cobranca"].pix_copia_e_cola == "pix"
        assert Pagamento.objects.count() == 1
        assert len(gateway.criadas) == 1
        assert gateway.recuperadas == [Pagamento.objects.get()]

    def test_sessao_antiga_encerrada_cancela_o_pagamento_e_cria_outro(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        antigo = PagamentoFactory(pedido=pedido, id_externo="cs_antiga")
        client.force_login(pedido.usuario)
        gateway = GatewayFake(recuperada=None)

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        antigo.refresh_from_db()
        assert antigo.status == Status.CANCELADO
        evento = antigo.eventos.get()
        assert evento.origem == "checkout"
        assert evento.tipo_evento == "cobranca_encerrada"
        novo = pedido.pagamentos.exclude(pk=antigo.pk).get()
        assert novo.status == Status.PENDENTE
        assert novo.id_externo == "cs_nova"

    def test_falha_ao_recuperar_a_sessao_nao_cria_outra(self, client, caplog):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        antigo = PagamentoFactory(pedido=pedido, id_externo="cs_antiga")
        client.force_login(pedido.usuario)
        gateway = GatewayFake(recuperar_falha=True)

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.views"):
            response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert (
            "Não foi possível iniciar o pagamento agora. Tente novamente em instantes."
            in _mensagens(response)
        )
        antigo.refresh_from_db()
        assert antigo.status == Status.PENDENTE
        assert pedido.pagamentos.count() == 1
        assert gateway.criadas == []
        assert "Falha ao recuperar a cobrança" in caplog.text
        assert caplog.records[0].levelno == logging.ERROR
        assert caplog.records[0].exc_info is not None

    def test_pendente_sem_id_externo_nao_e_reutilizado(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        PagamentoFactory(pedido=pedido, id_externo="")
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert gateway.recuperadas == []
        assert pedido.pagamentos.count() == 2

    def test_falha_ao_criar_cobranca_cancela_o_pagamento(self, client, caplog):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.views"):
            response = _post_iniciar(client, GatewayFake(criar_falha=True), pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert (
            "Não foi possível iniciar o pagamento agora. Tente novamente em instantes."
            in _mensagens(response)
        )
        pagamento = Pagamento.objects.get()
        assert pagamento.status == Status.CANCELADO
        assert pagamento.eventos.get().tipo_evento == "cobranca_falhou"
        assert "Falha ao criar cobrança" in caplog.text
        assert caplog.records[0].levelno == logging.ERROR
        assert caplog.records[0].exc_info is not None

    def test_provedor_com_url_de_pagamento_redireciona(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            cobranca=CobrancaCriada(
                id_externo="x", url_pagamento="https://pagar.example.com/x"
            )
        )

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "https://pagar.example.com/x"


def _situacao_concluida(pagamento, status):
    return SituacaoCobranca(
        status=status, cobrado=valor_cobrado_de(pagamento), concluida=True
    )


class TestPagamentoIniciarViewCobrancaConcluida:
    """Issue #197: "Pagar agora" com a cobrança já concluída nunca
    cancela o Pagamento nem cria outra cobrança."""

    def _setup(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        pagamento = PagamentoFactory(pedido=pedido, id_externo="cs_concluida")
        produto = ProdutoFactory()
        PedidoItem.objects.create(pedido=pedido, produto=produto, preco=produto.preco)
        client.force_login(pedido.usuario)
        return pedido, pagamento, produto

    def test_sessao_paga_sem_webhook_aprova_na_hora(self, client):
        pedido, pagamento, produto = self._setup(client)
        gateway = GatewayFake(
            recuperar_concluida=True,
            situacao=_situacao_concluida(pagamento, Status.APROVADO),
        )

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert "Pagamento confirmado! O conteúdo comprado já está liberado." in (
            _mensagens(response)
        )
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.id_transacao_externo == "pi_consultado"
        assert ProdutoUsuario.objects.filter(
            usuario=pedido.usuario, produto=produto
        ).exists()
        assert gateway.criadas == []
        assert pedido.pagamentos.count() == 1

    def test_boleto_aguardando_mostra_em_processamento(self, client):
        pedido, pagamento, produto = self._setup(client)
        gateway = GatewayFake(
            recuperar_concluida=True,
            situacao=_situacao_concluida(pagamento, Status.PENDENTE),
        )

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert any("em processamento" in m for m in _mensagens(response))
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert not pagamento.eventos.exists()
        assert gateway.criadas == []
        assert pedido.pagamentos.count() == 1
        assert not ProdutoUsuario.objects.filter(
            usuario=pedido.usuario, produto=produto
        ).exists()

    def test_falha_ao_consultar_a_sessao_concluida_nao_cancela(self, client, caplog):
        pedido, pagamento, _produto = self._setup(client)
        gateway = GatewayFake(
            recuperar_concluida=True, situacao=ConsultaFalhou("fora do ar")
        )

        with caplog.at_level(logging.WARNING, logger="omiva.pagamentos.views"):
            response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.FOUND
        assert any("em processamento" in m for m in _mensagens(response))
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert gateway.criadas == []
        assert "Falha ao consultar a cobrança concluída" in caplog.text

    def test_aprovacao_tardia_de_pagamento_cancelado_concede_acesso_e_alerta(
        self, client, mailoutbox, django_capture_on_commit_callbacks
    ):
        """Fallback: um CANCELADO (ex.: pelo bug antigo) cuja cobrança a
        provedor aprovou é reaberto pelo webhook e a equipe é avisada."""
        pedido, pagamento, produto = self._setup(client)
        Pagamento.objects.filter(pk=pagamento.pk).update(status=Status.CANCELADO)
        pagamento.refresh_from_db()

        with django_capture_on_commit_callbacks(execute=True):
            response = _post_webhook(
                client, GatewayFake(_evento(pagamento, Status.APROVADO))
            )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ProdutoUsuario.objects.filter(
            usuario=pedido.usuario, produto=produto
        ).exists()
        # O outro é o de pagamento confirmado ao cliente (ver test_emails.py).
        (alerta,) = [m for m in mailoutbox if "depois de cancelado" in m.subject]
        assert alerta.to != [pedido.usuario.email]


def _get_com_gateway(client, url, gateway):
    with patch("omiva.pagamentos.services.obter_gateway", return_value=gateway):
        return client.get(url)


class TestPedidoDetalharConsultaCobranca:
    """A página do pedido consulta a cobrança pendente a cada abertura
    (issue #197), para nunca oferecer "Pagar agora" sobre uma cobrança já
    paga ou aguardando compensação."""

    def _setup(self, client):
        pagamento = PagamentoFactory(id_externo="cs_1")
        client.force_login(pagamento.pedido.usuario)
        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido.pk})
        return pagamento, url

    def test_boleto_aguardando_esconde_o_botao(self, client):
        pagamento, url = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.PENDENTE))

        response = _get_com_gateway(client, url, gateway)

        assert response.context["pagamento_em_processamento"]
        assert "Pagamento em processamento." in response.content.decode()
        assert _url_iniciar(pagamento.pedido) not in response.content.decode()

    def test_sessao_paga_aprova_ao_abrir_a_pagina(self, client):
        pagamento, url = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.APROVADO))

        response = _get_com_gateway(client, url, gateway)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert response.context["tem_pagamento_aprovado"]
        assert _url_iniciar(pagamento.pedido) not in response.content.decode()

    def test_sessao_aberta_mostra_o_botao(self, client):
        pagamento, url = self._setup(client)
        gateway = GatewayFake(
            situacao=SituacaoCobranca(
                status=Status.PENDENTE, cobrado=valor_cobrado_de(pagamento)
            )
        )

        response = _get_com_gateway(client, url, gateway)

        assert not response.context["pagamento_em_processamento"]
        assert _url_iniciar(pagamento.pedido) in response.content.decode()

    def test_falha_do_provedor_mostra_o_botao(self, client):
        pagamento, url = self._setup(client)
        gateway = GatewayFake(situacao=ConsultaFalhou("fora do ar"))

        response = _get_com_gateway(client, url, gateway)

        assert response.status_code == HTTPStatus.OK
        assert _url_iniciar(pagamento.pedido) in response.content.decode()

    def test_retorno_aprova_sessao_paga(self, client):
        pagamento, _url = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.APROVADO))
        url = reverse(
            "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
        )

        response = _get_com_gateway(client, url, gateway)

        assert "Pagamento aprovado!" in response.content.decode()


class TestPagamentoIniciarViewPrazo:
    """Issue #155: o pedido guarda os preços do checkout só até o fim do
    prazo de pagamento (ConfiguracaoVendas.pedido_prazo_pagamento_horas)."""

    MENSAGEM = (
        "O prazo para pagar este pedido terminou. Faça uma nova compra, "
        "com os preços atuais."
    )

    @staticmethod
    def _pedido_criado_ha(**delta):
        pedido = PedidoFactory(preco=Decimal("80.00"))
        Pedido.objects.filter(pk=pedido.pk).update(
            data_criacao=timezone.now() - timedelta(**delta)
        )
        pedido.refresh_from_db()
        return pedido

    def test_pedido_vencido_nao_cria_cobranca(self, client):
        pedido = self._pedido_criado_ha(hours=25)
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert self.MENSAGEM in _mensagens(response)
        assert not pedido.pagamentos.exists()
        assert gateway.criadas == []

    def test_pedido_vencido_nao_retoma_sessao_aberta(self, client):
        pedido = self._pedido_criado_ha(hours=25)
        PagamentoFactory(pedido=pedido, id_externo="cs_aberta")
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_aberta", pix_copia_e_cola="pix")
        )

        response = _post_iniciar(client, gateway, pedido)

        assert self.MENSAGEM in _mensagens(response)
        assert gateway.recuperadas == []

    def test_pedido_cancelado_nao_cria_cobranca_mesmo_no_prazo(self, client):
        pedido = PedidoFactory(preco=Decimal("80.00"), cancelado_em=timezone.now())
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert self.MENSAGEM in _mensagens(response)
        assert gateway.criadas == []

    def test_prazo_alterado_no_admin_vale_sem_deploy(self, client):
        configuracao = ConfiguracaoVendas.carregar()
        configuracao.pedido_prazo_pagamento_horas = 48
        configuracao.save()
        pedido = self._pedido_criado_ha(hours=25)
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert gateway.criadas == [pedido.pagamentos.get()]
        assert gateway.expiracoes == [pedido.data_criacao + timedelta(hours=48)]


class TestPagamentoIniciarViewCupomEsgotado:
    """Issue #119: um pedido antigo deixa de reservar o uso do cupom; se
    outros pedidos o esgotaram nesse meio-tempo, não abre nova cobrança."""

    def _pedido_antigo_com_cupom(self, cupom):
        pedido = PedidoFactory(preco=Decimal("90.00"))
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("10"))
        Pedido.objects.filter(pk=pedido.pk).update(
            data_criacao=timezone.now() - timedelta(hours=2)
        )
        return pedido

    def test_cupom_esgotado_por_outro_pedido_bloqueia_nova_cobranca(self, client):
        cupom = CupomFactory(uso_maximo=1)
        pedido = self._pedido_antigo_com_cupom(cupom)
        outro = PedidoFactory()
        PedidoDesconto.objects.create(pedido=outro, cupom=cupom, valor=Decimal("10"))
        PagamentoFactory(pedido=outro, status=Status.APROVADO)
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert (
            f"O cupom {cupom.codigo} esgotou enquanto este pedido aguardava "
            "pagamento. Faça um novo pedido."
        ) in _mensagens(response)
        assert not pedido.pagamentos.exists()
        assert gateway.criadas == []

    def test_cupom_com_uso_livre_permite_pagar_pedido_antigo(self, client):
        cupom = CupomFactory(uso_maximo=1)
        pedido = self._pedido_antigo_com_cupom(cupom)
        client.force_login(pedido.usuario)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert gateway.criadas == [pedido.pagamentos.get()]

    def test_retomar_sessao_aberta_nao_revalida_o_cupom(self, client):
        """A cobrança já existe: retomá-la não abre uma nova, então não há
        uso a disputar."""
        cupom = CupomFactory(uso_maximo=1)
        pedido = self._pedido_antigo_com_cupom(cupom)
        PagamentoFactory(pedido=pedido, id_externo="cs_aberta")
        Pagamento.objects.filter(pedido=pedido).update(
            data_criacao=timezone.now() - timedelta(hours=2)
        )
        outro = PedidoFactory()
        PedidoDesconto.objects.create(pedido=outro, cupom=cupom, valor=Decimal("10"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_aberta", pix_copia_e_cola="pix")
        )

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert gateway.criadas == []


class TestPagamentoIniciarViewForaDeVenda:
    """Pedido com item que saiu de venda depois do checkout não
    retoma nem abre cobrança, mas o que o cliente já pagou é honrado."""

    def _pedido(self, client, **produto):
        produto = ProdutoFactory(**{"preco": Decimal("100.00"), **produto})
        pedido = PedidoFactory(preco=Decimal("100.00"), item=produto)
        client.force_login(pedido.usuario)
        return pedido, produto

    def _assert_bloqueado(self, response, pedido, produto):
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert (
            f'Este pedido tem itens que não estão mais à venda: "{produto}". '
            "Faça uma nova compra com os itens disponíveis."
        ) in _mensagens(response)

    def test_item_a_venda_permite_pagar(self, client):
        pedido, _ = self._pedido(client)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.OK
        assert gateway.criadas == [pedido.pagamentos.get()]

    @pytest.mark.parametrize(
        "produto",
        [
            {"publicado": False},
            {"suspenso": True, "suspenso_em": timezone.now()},
            {"produtor__usuario__is_active": False},
            {"preco": Decimal("0.00")},
            {"produtor__conta_recebimento": False},
        ],
        ids=["rascunho", "suspenso", "dono_inativo", "preco_zero", "dono_sem_conta"],
    )
    def test_item_fora_de_venda_nao_cria_cobranca(self, client, produto):
        pedido, produto = self._pedido(client, **produto)
        gateway = GatewayFake()

        response = _post_iniciar(client, gateway, pedido)

        self._assert_bloqueado(response, pedido, produto)
        assert not pedido.pagamentos.exists()
        assert gateway.criadas == []

    def test_item_fora_de_venda_nao_retoma_sessao_aberta(self, client):
        pedido, produto = self._pedido(client, publicado=False)
        pagamento = PagamentoFactory(pedido=pedido, id_externo="cs_aberta")
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_aberta", pix_copia_e_cola="pix")
        )

        response = _post_iniciar(client, gateway, pedido)

        self._assert_bloqueado(response, pedido, produto)
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert gateway.criadas == []

    def test_sessao_ja_paga_e_aprovada_mesmo_com_item_fora_de_venda(self, client):
        pedido, produto = self._pedido(client, publicado=False)
        pagamento = PagamentoFactory(pedido=pedido, id_externo="cs_concluida")
        gateway = GatewayFake(
            recuperar_concluida=True,
            situacao=_situacao_concluida(pagamento, Status.APROVADO),
        )

        _post_iniciar(client, gateway, pedido)

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ProdutoUsuario.objects.filter(
            usuario=pedido.usuario, produto=produto
        ).exists()


@pytest.mark.usefixtures("ratelimit_ligado")
class TestPagamentoIniciarViewRateLimit:
    def test_decimo_primeiro_post_no_minuto_recebe_429(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_nova", pix_copia_e_cola="pix")
        )

        for _ in range(10):
            response = _post_iniciar(client, gateway, pedido)
            assert response.status_code == HTTPStatus.OK

        response = _post_iniciar(client, gateway, pedido)

        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS

    def test_usuarios_diferentes_nao_compartilham_o_balde(self, client):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_nova", pix_copia_e_cola="pix")
        )
        for _ in range(10):
            _post_iniciar(client, gateway, pedido)

        outro_pedido = PedidoFactory(preco=Decimal("100.00"))
        outro_client = Client()
        outro_client.force_login(outro_pedido.usuario)
        outro_gateway = GatewayFake(
            cobranca=CobrancaCriada(id_externo="cs_outro", pix_copia_e_cola="pix")
        )

        response = _post_iniciar(outro_client, outro_gateway, outro_pedido)

        assert response.status_code == HTTPStatus.OK


@pytest.mark.django_db(transaction=True)
class TestConcorrenciaIniciarView:
    """Duplo clique real: duas requisições concorrentes (threads separadas,
    não duas chamadas sequenciais no mesmo teste) para o mesmo pedido. O
    select_for_update no Pedido (ver PagamentoIniciarView) deve serializá-las
    de forma que só uma cobrança seja criada no gateway."""

    def test_dois_posts_simultaneos_resultam_em_uma_unica_sessao(self):
        pedido = PedidoFactory(preco=Decimal("100.00"))
        gateway = GatewayFake(
            recuperada=CobrancaCriada(id_externo="cs_nova", pix_copia_e_cola="pix")
        )
        clientes = []
        for _ in range(2):
            cliente = Client()
            cliente.force_login(pedido.usuario)
            clientes.append(cliente)

        barreira = threading.Barrier(2)
        respostas = []

        def postar(cliente):
            try:
                barreira.wait()
                respostas.append(cliente.post(_url_iniciar(pedido)))
            finally:
                connection.close()

        with patch("omiva.pagamentos.views.obter_gateway", return_value=gateway):
            threads = [
                threading.Thread(target=postar, args=(cliente,)) for cliente in clientes
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        assert len(respostas) == 2
        assert all(r.status_code == HTTPStatus.OK for r in respostas)
        assert Pagamento.objects.count() == 1
        assert len(gateway.criadas) == 1
        assert len(gateway.recuperadas) == 1


def _evento(
    pagamento,
    status,
    *,
    tipo_evento="checkout.session.completed",
    id_evento="evt_1",
    cobrado=None,
):
    return EventoWebhook(
        id_externo=pagamento.id_externo,
        status=status,
        tipo_evento=tipo_evento,
        payload={"id": id_evento},
        id_evento_externo=id_evento,
        cobrado=cobrado or valor_cobrado_de(pagamento),
    )


def _evento_estorno(pagamento, id_transacao, *, id_evento="evt_ref"):
    """Refund total localizado pelo metadata `pagamento_id`, trazendo o
    PaymentIntent `id_transacao`."""
    return EventoWebhook(
        id_externo="",
        pagamento_id=pagamento.pk,
        status=Status.ESTORNADO,
        tipo_evento="refund.created",
        payload={},
        id_evento_externo=id_evento,
        id_transacao_externo=id_transacao,
    )


def _post_webhook(client, gateway):
    with patch("omiva.pagamentos.views.obter_gateway", return_value=gateway):
        return client.post(URL_WEBHOOK, data="{}", content_type="application/json")


class TestPagamentoWebhookView:
    def test_assinatura_invalida_retorna_400(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="omiva.pagamentos.views"):
            response = _post_webhook(client, GatewayFake(invalido=True))

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert "assinatura ou payload inválido" in caplog.text.lower()
        assert caplog.records[0].levelno == logging.WARNING
        assert not Pagamento.objects.exists()
        assert not PagamentoEvento.objects.exists()

    def test_provedor_desconhecido_retorna_400(self, client):
        url = reverse(
            "pagamentos:pagamento_webhook", kwargs={"provedor": "inexistente"}
        )

        response = client.post(url, data="{}", content_type="application/json")

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_evento_ignorado_retorna_200_sem_tocar_no_banco(self, client, caplog):
        evento = EventoWebhook(
            id_externo="",
            status=Status.PENDENTE,
            tipo_evento="x",
            payload={},
            ignorar=True,
        )

        with caplog.at_level(logging.INFO, logger="omiva.pagamentos.views"):
            response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        assert not Pagamento.objects.exists()
        assert "ignorado" in caplog.text.lower()
        assert caplog.records[0].levelno == logging.INFO

    def test_aprovado_concede_acesso(self, client):
        pagamento = PagamentoFactory()
        produto = ProdutoFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, produto=produto, preco=produto.preco
        )

        response = _post_webhook(
            client, GatewayFake(_evento(pagamento, Status.APROVADO))
        )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        assert pagamento.eventos.get().id_evento_externo == "evt_1"

    def test_valor_cobrado_divergente_nao_aprova_e_responde_200(self, client, caplog):
        pagamento = PagamentoFactory()
        produto = ProdutoFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, produto=produto, preco=produto.preco
        )
        evento = _evento(
            pagamento,
            Status.APROVADO,
            cobrado=valor_cobrado_de(pagamento, centavos=1),
        )

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.services"):
            response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert pagamento.eventos.get().id_evento_externo == "evt_1"
        assert not ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        assert "NÃO aprovado" in caplog.text
        assert caplog.records[0].levelno == logging.ERROR

    def test_async_payment_succeeded_tambem_e_conferido(self, client):
        pagamento = PagamentoFactory()
        evento = _evento(
            pagamento,
            Status.APROVADO,
            tipo_evento="checkout.session.async_payment_succeeded",
            cobrado=valor_cobrado_de(pagamento, moeda="usd"),
        )

        _post_webhook(client, GatewayFake(evento))

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE

    def test_aprovado_concede_acesso_a_ebook(self, client):
        pagamento = PagamentoFactory()
        ebook = EbookFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, produto=ebook, preco=ebook.preco
        )

        response = _post_webhook(
            client, GatewayFake(_evento(pagamento, Status.APROVADO))
        )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=ebook
        ).exists()

    def test_aprovado_grava_o_id_da_transacao(self, client):
        pagamento = PagamentoFactory()
        evento = EventoWebhook(
            id_externo=pagamento.id_externo,
            status=Status.APROVADO,
            tipo_evento="checkout.session.completed",
            payload={},
            id_evento_externo="evt_pi",
            id_transacao_externo="pi_123",
        )

        _post_webhook(client, GatewayFake(evento))

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_123"

    def test_resend_do_completed_preenche_o_id_da_transacao_sem_regredir(self, client):
        """Um pagamento aprovado antes de o campo existir ganha o
        PaymentIntent por um "resend" do evento, mesmo estando ESTORNADO
        (a transição é recusada, mas o id é gravado)."""
        pagamento = PagamentoFactory(status=Status.ESTORNADO)
        evento = EventoWebhook(
            id_externo=pagamento.id_externo,
            status=Status.APROVADO,
            tipo_evento="checkout.session.completed",
            payload={},
            id_evento_externo="evt_resend",
            id_transacao_externo="pi_resend",
        )

        _post_webhook(client, GatewayFake(evento))

        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert pagamento.id_transacao_externo == "pi_resend"

    def test_id_da_transacao_nao_e_sobrescrito(self, client):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_original"
        )
        evento = EventoWebhook(
            id_externo=pagamento.id_externo,
            status=Status.APROVADO,
            tipo_evento="checkout.session.completed",
            payload={},
            id_evento_externo="evt_outro",
            id_transacao_externo="pi_outro",
        )

        _post_webhook(client, GatewayFake(evento))

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_original"

    def test_evento_localizado_por_pagamento_id(self, client):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_ref"
        )
        evento = _evento_estorno(pagamento, "pi_ref")

        response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO

    def test_estorno_de_outra_transacao_e_ignorado(self, client, caplog):
        """Issue #201: `pagamento_id` válido, mas o PaymentIntent do evento
        não é o deste Pagamento (ex.: estorno do #42 feito em outro ambiente
        na mesma conta do provedor). Não estorna, não revoga acesso e não
        grava o evento no Pagamento."""
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_daqui"
        )
        produto = ProdutoFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, produto=produto, preco=produto.preco
        )
        pagamento.pedido.conceder_acesso()

        with caplog.at_level(logging.WARNING, logger="omiva.pagamentos.services"):
            response = _post_webhook(
                client, GatewayFake(_evento_estorno(pagamento, "pi_de_la"))
            )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert not pagamento.eventos.exists()
        assert ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()
        assert "não é a do pagamento" in caplog.text

    def test_estorno_sem_transacao_no_evento_e_ignorado(self, client):
        pagamento = PagamentoFactory(
            status=Status.APROVADO, id_transacao_externo="pi_daqui"
        )

        _post_webhook(client, GatewayFake(_evento_estorno(pagamento, "")))

        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    def test_sem_transacao_gravada_consulta_o_provedor_antes_de_comparar(self, client):
        pagamento = PagamentoFactory(status=Status.APROVADO)

        _post_webhook(client, GatewayFake(_evento_estorno(pagamento, "pi_consultado")))

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == "pi_consultado"
        assert pagamento.status == Status.ESTORNADO

    def test_sem_transacao_gravada_nao_adota_a_do_evento(self, client):
        """A transação de um evento alheio nunca é gravada no Pagamento: só
        a da cobrança dele, consultada no provedor."""
        pagamento = PagamentoFactory(status=Status.APROVADO)

        _post_webhook(
            client,
            GatewayFake(_evento_estorno(pagamento, "pi_de_la"), id_transacao=""),
        )

        pagamento.refresh_from_db()
        assert pagamento.id_transacao_externo == ""
        assert pagamento.status == Status.APROVADO

    def test_falha_ao_consultar_a_transacao_responde_500(self, client):
        """500 para o provedor reentregar: a consulta é tentada de novo."""
        pagamento = PagamentoFactory(status=Status.APROVADO)
        gateway = GatewayFake(
            _evento_estorno(pagamento, "pi_x"), id_transacao=ConsultaFalhou("rede")
        )

        response = _post_webhook(client, gateway)

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert not pagamento.eventos.exists()

    def test_pagamento_desconhecido_retorna_200_e_loga(self, client, caplog):
        """200, não 404: o provedor reentregaria por dias um evento cujo
        Pagamento não existe (ambiente errado, registro perdido) e isso não
        se resolve com reentrega."""
        evento = EventoWebhook(
            id_externo="cs_nao_existe",
            status=Status.APROVADO,
            tipo_evento="x",
            payload={},
        )

        with caplog.at_level(logging.WARNING, logger="omiva.pagamentos.views"):
            response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        assert "pagamento não encontrado" in caplog.text.lower()
        assert caplog.records[0].levelno == logging.WARNING
        assert not Pagamento.objects.exists()

    def test_reentrega_do_mesmo_evento_e_ignorada(self, client):
        pagamento = PagamentoFactory()
        gateway = GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="evt_dup"))

        primeira = _post_webhook(client, gateway)
        segunda = _post_webhook(client, gateway)

        assert primeira.status_code == HTTPStatus.OK
        assert segunda.status_code == HTTPStatus.OK
        assert pagamento.eventos.count() == 1
        assert pagamento.pedido.historico.filter(status_novo="pago").count() == 1

    def test_transicao_invalida_responde_200_e_nao_regride(self, client):
        """Uma reentrega do evento de aprovação depois do estorno não pode
        voltar o pagamento para APROVADO. Responde 200 mesmo assim: o
        provedor não deve reenviar o evento."""
        pagamento = PagamentoFactory(status=Status.ESTORNADO)

        response = _post_webhook(
            client,
            GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="evt_resend")),
        )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert pagamento.eventos.count() == 1

    def test_eventos_de_estorno_fora_de_ordem_nao_reconcedem_acesso(self, client):
        pagamento = PagamentoFactory(status=Status.APROVADO)
        produto = ProdutoFactory()
        PedidoItem.objects.create(
            pedido=pagamento.pedido, produto=produto, preco=produto.preco
        )
        pagamento.pedido.conceder_acesso()

        _post_webhook(
            client,
            GatewayFake(
                _evento(
                    pagamento,
                    Status.ESTORNADO,
                    tipo_evento="refund.created",
                    id_evento="evt_a",
                )
            ),
        )
        _post_webhook(
            client,
            GatewayFake(
                _evento(
                    pagamento,
                    Status.APROVADO,
                    tipo_evento="refund.updated",
                    id_evento="evt_b",
                )
            ),
        )

        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert not ProdutoUsuario.objects.filter(
            usuario=pagamento.pedido.usuario, produto=produto
        ).exists()

    def test_estorno_preserva_acesso_se_outro_pedido_aprovado_da_o_mesmo_produto(
        self, client
    ):
        """O estorno de um Pagamento não deve tirar o acesso concedido por
        outro Pagamento aprovado do mesmo usuário para o mesmo módulo."""
        usuario = UsuarioFactory()
        produto = ProdutoFactory()

        pagamento_1 = PagamentoFactory(status=Status.APROVADO)
        pagamento_1.pedido.usuario = usuario
        pagamento_1.pedido.save()
        PedidoItem.objects.create(
            pedido=pagamento_1.pedido, produto=produto, preco=produto.preco
        )
        pagamento_1.pedido.conceder_acesso()

        pagamento_2 = PagamentoFactory(status=Status.APROVADO)
        pagamento_2.pedido.usuario = usuario
        pagamento_2.pedido.save()
        PedidoItem.objects.create(
            pedido=pagamento_2.pedido, produto=produto, preco=produto.preco
        )
        pagamento_2.pedido.conceder_acesso()

        response = _post_webhook(
            client,
            GatewayFake(
                _evento(
                    pagamento_1,
                    Status.ESTORNADO,
                    tipo_evento="refund.created",
                    id_evento="evt_estorno_1",
                )
            ),
        )

        assert response.status_code == HTTPStatus.OK
        pagamento_1.refresh_from_db()
        assert pagamento_1.status == Status.ESTORNADO
        assert ProdutoUsuario.objects.filter(usuario=usuario, produto=produto).exists()


class TestPedidoStatusPagamentoView:
    """Issue #210: endpoint que o JS das telas de "pagamento em
    processamento" consulta. Só lê o banco."""

    @staticmethod
    def _url(pedido):
        return reverse("pagamentos:pedido_status", kwargs={"pedido_pk": pedido.pk})

    def _get(self, client, pedido):
        with (
            patch("omiva.pagamentos.views.obter_gateway") as obter_views,
            patch("omiva.pagamentos.services.obter_gateway") as obter_services,
        ):
            response = client.get(self._url(pedido))
        obter_views.assert_not_called()
        obter_services.assert_not_called()
        return response

    def test_anonimo_sem_o_pedido_na_sessao_recebe_404(self, client):
        pedido = PedidoFactory()

        response = client.get(self._url(pedido))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_pedido_de_outro_usuario_retorna_404(self, client):
        pagamento = PagamentoFactory(id_externo="cs_1")
        client.force_login(UsuarioFactory())

        response = self._get(client, pagamento.pedido)

        assert response.status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize(
        ("status", "esperado"),
        [
            (Status.PENDENTE, "pendente"),
            (Status.APROVADO, "aprovado"),
            (Status.RECUSADO, "recusado"),
            (Status.CANCELADO, "recusado"),
        ],
    )
    def test_status_do_pagamento(self, client, status, esperado):
        pagamento = PagamentoFactory(id_externo="cs_1", status=status)
        client.force_login(pagamento.pedido.usuario)

        response = self._get(client, pagamento.pedido)

        assert response.status_code == HTTPStatus.OK
        assert response.json() == {"status": esperado}
        assert "no-cache" in response["Cache-Control"]

    def test_aprovado_vence_tentativas_anteriores(self, client):
        pedido = PedidoFactory()
        PagamentoFactory(pedido=pedido, id_externo="cs_1", status=Status.RECUSADO)
        PagamentoFactory(pedido=pedido, id_externo="cs_2", status=Status.APROVADO)
        client.force_login(pedido.usuario)

        assert self._get(client, pedido).json() == {"status": "aprovado"}

    def test_cobranca_pendente_vence_tentativa_recusada(self, client):
        pedido = PedidoFactory()
        PagamentoFactory(pedido=pedido, id_externo="cs_1", status=Status.RECUSADO)
        PagamentoFactory(pedido=pedido, id_externo="cs_2", status=Status.PENDENTE)
        client.force_login(pedido.usuario)

        assert self._get(client, pedido).json() == {"status": "pendente"}

    def test_pendente_sem_cobranca_nao_conta_como_pendente(self, client):
        """Pagamento cuja cobrança nunca foi criada no provedor não tem como
        ser aprovado: a tela não deve esperar por ele."""
        pagamento = PagamentoFactory(id_externo="", status=Status.PENDENTE)
        client.force_login(pagamento.pedido.usuario)

        assert self._get(client, pagamento.pedido).json() == {"status": "recusado"}

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_rate_limit(self, client):
        pagamento = PagamentoFactory(id_externo="cs_1")
        client.force_login(pagamento.pedido.usuario)
        url = self._url(pagamento.pedido)

        respostas = [client.get(url).status_code for _ in range(31)]

        assert respostas[:30] == [HTTPStatus.OK] * 30
        assert respostas[30] == HTTPStatus.TOO_MANY_REQUESTS


class TestTelasDePagamentoEmProcessamento:
    """Issue #210: só as telas com pagamento pendente carregam o JS de
    status e os painéis que ele alterna."""

    @staticmethod
    def _url_status(pedido):
        return reverse("pagamentos:pedido_status", kwargs={"pedido_pk": pedido.pk})

    def _setup(self, client):
        pagamento = PagamentoFactory(id_externo="cs_1")
        client.force_login(pagamento.pedido.usuario)
        return pagamento

    def test_pedido_em_processamento_consulta_o_status(self, client):
        pagamento = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.PENDENTE))
        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido.pk})

        conteudo = _get_com_gateway(client, url, gateway).content.decode()

        assert self._url_status(pagamento.pedido) in conteudo
        assert "pagamentos/js/status_pagamento.js" in conteudo
        assert 'data-status-pagamento="aprovado"' in conteudo
        assert reverse("conteudos:meus_conteudos") in conteudo

    def test_pedido_com_sessao_aberta_nao_consulta_o_status(self, client):
        pagamento = self._setup(client)
        gateway = GatewayFake(
            situacao=SituacaoCobranca(
                status=Status.PENDENTE, cobrado=valor_cobrado_de(pagamento)
            )
        )
        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido.pk})

        conteudo = _get_com_gateway(client, url, gateway).content.decode()

        assert self._url_status(pagamento.pedido) not in conteudo
        assert "pagamentos/js/status_pagamento.js" not in conteudo

    @staticmethod
    def _url_retorno(pagamento):
        return reverse(
            "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
        )

    def test_retorno_de_boleto_avisa_a_compensacao_e_consulta_o_status(self, client):
        pagamento = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.PENDENTE))

        response = _get_com_gateway(client, self._url_retorno(pagamento), gateway)

        conteudo = response.content.decode()
        assert response.context["pagamento_em_processamento"]
        assert "Pagamento em processamento" in conteudo
        assert "até 1 dia útil" in conteudo
        assert self._url_status(pagamento.pedido) in conteudo
        assert "pagamentos/js/status_pagamento.js" in conteudo

    def test_retorno_com_consulta_falha_consulta_o_status(self, client):
        """Webhook segurando a linha ou provedor fora do ar: a tela fica em
        "Confirmando..." e passa a acompanhar o banco."""
        pagamento = self._setup(client)
        gateway = GatewayFake(situacao=ConsultaFalhou("fora do ar"))

        response = _get_com_gateway(client, self._url_retorno(pagamento), gateway)

        conteudo = response.content.decode()
        assert not response.context["pagamento_em_processamento"]
        assert "Confirmando seu pagamento..." in conteudo
        assert self._url_status(pagamento.pedido) in conteudo

    def test_retorno_aprovado_nao_consulta_o_status(self, client):
        pagamento = self._setup(client)
        gateway = GatewayFake(situacao=_situacao_concluida(pagamento, Status.APROVADO))

        response = _get_com_gateway(client, self._url_retorno(pagamento), gateway)

        conteudo = response.content.decode()
        assert "Pagamento aprovado!" in conteudo
        assert reverse("conteudos:meus_conteudos") in conteudo
        assert "pagamentos/js/status_pagamento.js" not in conteudo
