"""Reembolso pedido pelo comprador dentro da garantia do produto (#9): só a
conta dona do pedido, com o pagamento aprovado e no prazo; o estorno do que
falta é disparado na hora e o webhook o confirma."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from omiva.conteudos.models import ProdutoUsuario
from omiva.financeiro import services as financeiro
from omiva.financeiro.models import Lancamento
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.gateways import EstornoFalhou
from omiva.pagamentos.gateways import EstornoInformado
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.models import Reembolso
from omiva.pagamentos.services import aplicar_status
from omiva.pagamentos.services import pode_pedir_reembolso
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.acesso import CHAVE_SESSAO
from omiva.vendas.tests.factories import PedidoComItemFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


class GatewayEstornoFalho(GatewayFalso):
    def estornar(self, pagamento, *, centavos, rateio, chave):
        raise EstornoFalhou


@pytest.fixture
def gateway():
    falso = GatewayFalso()
    with patch("omiva.pagamentos.services.obter_gateway", return_value=falso):
        yield falso


@pytest.fixture
def comprador():
    return UsuarioFactory()


def _aplicar(pagamento, status):
    with transaction.atomic():
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento.pk)
        aplicar_status(pagamento, status, origem=PagamentoEvento.Origem.WEBHOOK)
    pagamento.refresh_from_db()
    return pagamento


def _venda(comprador, *, garantia_dias=7):
    """Pagamento Pix aprovado agora, com rateio e acesso concedido."""
    pedido = PedidoComItemFactory(usuario=comprador, garantia_dias=garantia_dias)
    calculo = financeiro.calcular_para_pedido(pedido)
    pagamento = PagamentoFactory(
        pedido=pedido,
        valor=de_centavos(calculo.total_centavos),
        id_transacao_externo="tr_1",
        rateio=False,
    )
    financeiro.registrar_rateio(
        pagamento, calculo, financeiro.produtor_do_pedido(pedido)
    )
    return _aplicar(pagamento, Status.APROVADO)


@pytest.fixture
def pagamento(comprador):
    return _venda(comprador)


def _url(pagamento):
    return reverse(
        "pagamentos:pedido_reembolso", kwargs={"pedido_pk": pagamento.pedido_id}
    )


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _vencer(pagamento):
    pagamento.garantia_ate = timezone.now() - timedelta(seconds=1)
    pagamento.save(update_fields=["garantia_ate"])


class TestPrazo:
    @pytest.mark.parametrize("dias", [7, 15, 30])
    def test_vale_ate_o_fim_da_garantia_do_pedido(self, comprador, dias):
        pagamento = _venda(comprador, garantia_dias=dias)
        fim = pagamento.aprovado_em + timedelta(days=dias)
        pedido = pagamento.pedido

        assert pagamento.garantia_ate == fim
        assert pode_pedir_reembolso(pedido, comprador, agora=fim - timedelta(days=1))
        assert pode_pedir_reembolso(pedido, comprador, agora=fim)
        assert not pode_pedir_reembolso(
            pedido, comprador, agora=fim + timedelta(seconds=1)
        )

    def test_fora_do_prazo_o_botao_some_e_a_view_recusa(
        self, client, comprador, pagamento, gateway
    ):
        _vencer(pagamento)
        client.force_login(comprador)

        pagina = client.get(
            reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido_id})
        )
        response = client.post(_url(pagamento), {"motivo": "", "comentario": ""})

        assert _url(pagamento) not in pagina.content.decode()
        assert response.status_code == HTTPStatus.FOUND
        assert "a garantia terminou" in _mensagens(response)[0]
        assert not Reembolso.objects.exists()
        assert not [c for c, _ in gateway.chamadas if c == "estornar"]

    def test_em_disputa_nao_pode(self, client, comprador, pagamento, gateway):
        _aplicar(pagamento, Status.EM_DISPUTA)
        client.force_login(comprador)

        response = client.post(_url(pagamento), {})

        assert response.status_code == HTTPStatus.FOUND
        assert not Reembolso.objects.exists()


def _guardar_na_sessao(client, pagamento):
    """Pedido guardado na sessão, como o checkout sem login deixa."""
    sessao = client.session
    sessao[CHAVE_SESSAO] = [pagamento.pedido_id]
    sessao.save()


class TestQuemPode:
    def test_anonimo_vai_para_o_login_mesmo_com_o_pedido_na_sessao(
        self, client, pagamento
    ):
        _guardar_na_sessao(client, pagamento)

        response = client.get(_url(pagamento))

        assert response.status_code == HTTPStatus.FOUND
        assert reverse("account_login") in response["Location"]

    def test_pagina_do_pedido_na_sessao_pede_login_para_reembolsar(
        self, client, pagamento
    ):
        _guardar_na_sessao(client, pagamento)

        pagina = client.get(
            reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido_id})
        )

        conteudo = pagina.content.decode()
        assert pagina.status_code == HTTPStatus.OK
        assert "Para pedir o reembolso, entre na sua conta." in conteudo
        assert _url(pagamento) not in conteudo

    def test_outra_conta_recebe_404(self, client, pagamento, gateway):
        client.force_login(UsuarioFactory())

        assert client.get(_url(pagamento)).status_code == HTTPStatus.NOT_FOUND
        assert client.post(_url(pagamento), {}).status_code == HTTPStatus.NOT_FOUND
        assert not Reembolso.objects.exists()


class TestPedirReembolso:
    def test_pagina_de_confirmacao(self, client, comprador, pagamento):
        client.force_login(comprador)

        response = client.get(_url(pagamento))

        conteudo = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert "Valor a devolver: R$ 100,00" in conteudo
        assert "Confirmar reembolso" in conteudo

    def test_dispara_o_estorno_total_e_guarda_o_motivo(
        self,
        client,
        comprador,
        pagamento,
        gateway,
        mailoutbox,
        django_capture_on_commit_callbacks,
    ):
        client.force_login(comprador)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                _url(pagamento),
                {"motivo": "sem_tempo", "comentario": "Mudei de planos."},
            )

        reembolso = Reembolso.objects.get()
        estornos = [a for c, a in gateway.chamadas if c == "estornar"]
        assert response.status_code == HTTPStatus.FOUND
        assert _mensagens(response) == [
            "Reembolso solicitado. Avisaremos por e-mail quando ele for concluído."
        ]
        assert reembolso.usuario == comprador
        assert reembolso.motivo == Reembolso.Motivo.SEM_TEMPO
        assert reembolso.comentario == "Mudei de planos."
        assert reembolso.centavos == 10000
        assert reembolso.id_externo.startswith("est_falso_")
        assert [a["centavos"] for a in estornos] == [10000]
        assert pagamento.eventos.filter(
            origem=PagamentoEvento.Origem.COMPRADOR,
            tipo_evento="app.estorno_solicitado",
        ).exists()
        # O status só muda com a confirmação do gateway.
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert [m.to for m in mailoutbox] == [[comprador.email]]
        assert "Reembolso do pedido" in mailoutbox[0].subject
        assert "Valor a devolver: R$ 100,00" in mailoutbox[0].body

    def test_pedido_mostra_reembolso_solicitado(
        self, client, comprador, pagamento, gateway
    ):
        client.force_login(comprador)
        client.post(_url(pagamento), {})

        pagina = client.get(
            reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido_id})
        )

        conteudo = pagina.content.decode()
        assert "Reembolso solicitado em" in conteudo
        assert _url(pagamento) not in conteudo

    def test_segundo_pedido_e_recusado(self, client, comprador, pagamento, gateway):
        client.force_login(comprador)
        client.post(_url(pagamento), {})

        response = client.post(_url(pagamento), {})

        assert response.status_code == HTTPStatus.FOUND
        assert Reembolso.objects.count() == 1
        assert len([c for c, _ in gateway.chamadas if c == "estornar"]) == 1

    def test_depois_de_um_estorno_parcial_pede_o_resto(
        self, client, comprador, pagamento, gateway
    ):
        with transaction.atomic():
            financeiro.registrar_estorno(pagamento, EstornoInformado("re_1", 3000))
        client.force_login(comprador)

        client.post(_url(pagamento), {})

        assert Reembolso.objects.get().centavos == 7000
        assert [a["centavos"] for c, a in gateway.chamadas if c == "estornar"] == [7000]

    def test_falha_do_gateway_avisa_e_nao_grava(self, client, comprador, pagamento):
        client.force_login(comprador)

        with patch(
            "omiva.pagamentos.services.obter_gateway",
            return_value=GatewayEstornoFalho(),
        ):
            response = client.post(_url(pagamento), {})

        assert response.status_code == HTTPStatus.FOUND
        assert "Não conseguimos pedir o reembolso agora" in _mensagens(response)[0]
        assert not Reembolso.objects.exists()

    def test_meus_pedidos_mostra_o_botao_so_dentro_da_garantia(
        self, client, comprador, pagamento
    ):
        client.force_login(comprador)
        url_lista = reverse("vendas:pedido_usuario_listar")

        assert _url(pagamento) in client.get(url_lista).content.decode()
        _vencer(pagamento)
        assert _url(pagamento) not in client.get(url_lista).content.decode()


class TestConfirmacaoDoGateway:
    def test_estornado_revoga_o_acesso_debita_e_avisa(
        self,
        client,
        comprador,
        pagamento,
        gateway,
        mailoutbox,
        django_capture_on_commit_callbacks,
    ):
        client.force_login(comprador)
        client.post(_url(pagamento), {"motivo": "qualidade", "comentario": "Fraco."})
        produtor = pagamento.rateio.produtor
        assert ProdutoUsuario.objects.filter(usuario=comprador).exists()

        with django_capture_on_commit_callbacks(execute=True):
            pagamento = _aplicar(pagamento, Status.ESTORNADO)

        assert not ProdutoUsuario.objects.filter(usuario=comprador).exists()
        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 0, (
            "o estorno total zera a venda no livro-razão"
        )
        assert pagamento.lancamentos.filter(tipo=Lancamento.Tipo.ESTORNO).exists()
        por_destino = {m.to[0]: m for m in mailoutbox}
        assert "concluído" in por_destino[comprador.email].subject
        venda = por_destino[produtor.email]
        assert "reembolsada" in venda.subject
        assert "Não gostei da qualidade" in venda.body
        assert "Fraco." in venda.body

    def test_estorno_da_staff_tambem_avisa_sem_motivo(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            _aplicar(pagamento, Status.ESTORNADO)

        venda = next(m for m in mailoutbox if "reembolsada" in m.subject)
        assert "Motivo" not in venda.body


class TestContestacao:
    def test_aberta_e_perdida_avisam_o_produtor(
        self, pagamento, mailoutbox, django_capture_on_commit_callbacks
    ):
        produtor = pagamento.rateio.produtor

        with django_capture_on_commit_callbacks(execute=True):
            pagamento = _aplicar(pagamento, Status.EM_DISPUTA)
        with django_capture_on_commit_callbacks(execute=True):
            _aplicar(pagamento, Status.CHARGEBACK)

        assert [m.to for m in mailoutbox] == [[produtor.email], [produtor.email]]
        assert "contestada" in mailoutbox[0].subject
        assert "aceita pelo banco" in mailoutbox[1].subject
        assert "debitada do saldo" in mailoutbox[1].body


@pytest.mark.usefixtures("ratelimit_ligado")
def test_rate_limit(client, comprador, pagamento, gateway):
    client.force_login(comprador)
    for _ in range(5):
        client.post(_url(pagamento), {})

    response = client.post(_url(pagamento), {})

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS


def test_gateway_falso_simula_a_confirmacao(client, comprador, pagamento, gateway):
    client.force_login(comprador)
    client.post(_url(pagamento), {})
    reembolso = Reembolso.objects.get()
    url = reverse(
        "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
    )
    pedido = client.get(
        reverse("vendas:pedido_detalhar", kwargs={"pk": pagamento.pedido_id})
    )
    assert url in pedido.content.decode()

    client.post(url, {"acao": "confirmar_reembolso"})

    pagamento.refresh_from_db()
    assert pagamento.status == Status.ESTORNADO
    assert pagamento.estornos.filter(
        id_externo=reembolso.id_externo, centavos=10000
    ).exists()
