from __future__ import annotations

from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.urls import reverse

from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos.gateways import EventoWebhook
from gnp_lms.pagamentos.gateways import PagamentoGateway
from gnp_lms.pagamentos.gateways import WebhookInvalido
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.vendas.models import PedidoItem

pytestmark = pytest.mark.django_db

Status = Pagamento.Status
URL_WEBHOOK = reverse("pagamentos:pagamento_webhook", kwargs={"provedor": "stripe"})


class GatewayFake(PagamentoGateway):
    """Gateway de teste: devolve o EventoWebhook configurado, sem SDK nenhum."""

    provedor = Pagamento.Provedor.STRIPE

    def __init__(self, evento=None, *, invalido=False):
        self.evento = evento
        self.invalido = invalido

    def criar_cobranca(self, pagamento, return_url):
        raise NotImplementedError

    def processar_webhook(self, request):
        if self.invalido:
            raise WebhookInvalido
        return self.evento


def _evento(pagamento, status, *, tipo_evento="checkout.session.completed", id_evento="evt_1"):
    return EventoWebhook(
        id_externo=pagamento.id_externo,
        status=status,
        tipo_evento=tipo_evento,
        payload={"id": id_evento},
        id_evento_externo=id_evento,
    )


def _post_webhook(client, gateway):
    with patch("gnp_lms.pagamentos.views.obter_gateway", return_value=gateway):
        return client.post(URL_WEBHOOK, data="{}", content_type="application/json")


class TestPagamentoWebhookView:
    def test_assinatura_invalida_retorna_400(self, client):
        response = _post_webhook(client, GatewayFake(invalido=True))

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_provedor_desconhecido_retorna_400(self, client):
        url = reverse("pagamentos:pagamento_webhook", kwargs={"provedor": "inexistente"})

        response = client.post(url, data="{}", content_type="application/json")

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_evento_ignorado_retorna_200_sem_tocar_no_banco(self, client):
        evento = EventoWebhook(id_externo="", status=Status.PENDENTE, tipo_evento="x", payload={}, ignorar=True)

        response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        assert not Pagamento.objects.exists()

    def test_aprovado_concede_acesso(self, client):
        pagamento = PagamentoFactory()
        modulo = ModuloFactory()
        PedidoItem.objects.create(pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco)

        response = _post_webhook(client, GatewayFake(_evento(pagamento, Status.APROVADO)))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert ModuloUsuario.objects.filter(usuario=pagamento.pedido.usuario, modulo=modulo).exists()
        assert pagamento.eventos.get().id_evento_externo == "evt_1"

    def test_evento_localizado_por_pagamento_id(self, client):
        pagamento = PagamentoFactory(status=Status.APROVADO)
        evento = EventoWebhook(
            id_externo="",
            pagamento_id=pagamento.pk,
            status=Status.ESTORNADO,
            tipo_evento="refund.created",
            payload={},
            id_evento_externo="evt_ref",
        )

        response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO

    def test_pagamento_desconhecido_retorna_404(self, client):
        evento = EventoWebhook(id_externo="cs_nao_existe", status=Status.APROVADO, tipo_evento="x", payload={})

        response = _post_webhook(client, GatewayFake(evento))

        assert response.status_code == HTTPStatus.NOT_FOUND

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
        """Um "resend" de checkout.session.completed depois do estorno não
        pode voltar o pagamento para APROVADO. Responde 200 mesmo assim: a
        Stripe não deve reenviar o evento."""
        pagamento = PagamentoFactory(status=Status.ESTORNADO)

        response = _post_webhook(client, GatewayFake(_evento(pagamento, Status.APROVADO, id_evento="evt_resend")))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert pagamento.eventos.count() == 1

    def test_eventos_de_estorno_fora_de_ordem_nao_reconcedem_acesso(self, client):
        pagamento = PagamentoFactory(status=Status.APROVADO)
        modulo = ModuloFactory()
        PedidoItem.objects.create(pedido=pagamento.pedido, modulo=modulo, preco=modulo.preco)
        pagamento.pedido.conceder_acesso()

        _post_webhook(client, GatewayFake(_evento(pagamento, Status.ESTORNADO, tipo_evento="refund.created", id_evento="evt_a")))
        _post_webhook(client, GatewayFake(_evento(pagamento, Status.APROVADO, tipo_evento="refund.updated", id_evento="evt_b")))

        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert not ModuloUsuario.objects.filter(usuario=pagamento.pedido.usuario, modulo=modulo).exists()
