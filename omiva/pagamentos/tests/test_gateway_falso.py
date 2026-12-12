from __future__ import annotations

import json
from dataclasses import replace
from http import HTTPStatus

import pytest
from django.urls import reverse

from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Repasse
from omiva.financeiro.services import partes_para_gateway
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.pagamentos import gateways
from omiva.pagamentos.gateways import Assunto
from omiva.pagamentos.gateways import CobrancaFalhou
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import StatusRepasse
from omiva.pagamentos.gateways.base import MEIOS_DO_CHECKOUT
from omiva.pagamentos.gateways.falso import CABECALHO_ASSINATURA
from omiva.pagamentos.gateways.falso import TOKEN_RECUSADO
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.gateways.falso import assinar
from omiva.pagamentos.gateways.falso import payload_de_cobranca
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.services import comprador_do_pedido
from omiva.pagamentos.tests.contrato import ContratoGateway
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.tests.factories import PedidoComItemFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status
URL_WEBHOOK = reverse("pagamentos:pagamento_webhook", kwargs={"provedor": "falso"})


class TestContratoGatewayFalso(ContratoGateway):
    @pytest.fixture
    def gateway(self):
        return GatewayFalso()


def test_meios_do_checkout_sao_meios_declarados():
    assert set(MEIOS_DO_CHECKOUT) <= set(Meio.values)


class TestCobranca:
    def _pagamento(self, meio, **campos):
        pedido = PedidoComItemFactory()
        return PagamentoFactory(
            pedido=pedido, meio=meio, **{"id_externo": "", **campos}
        )

    def test_cartao_aprovado_e_recusado_pelo_token(self):
        gateway = GatewayFalso()
        aprovado = self._pagamento(Meio.CARTAO)
        recusado = self._pagamento(Meio.CARTAO)
        for pagamento, token in (
            (aprovado, "tok_falso_4242"),
            (recusado, TOKEN_RECUSADO),
        ):
            cobranca = gateway.criar_cobranca(
                pagamento,
                "",
                expira_em=None,
                rateio=partes_para_gateway(pagamento.rateio),
                comprador=comprador_do_pedido(pagamento.pedido),
                token_cartao=token,
            )
            pagamento.id_externo = cobranca.id_externo
            pagamento.save()

        assert gateway.consultar_status(aprovado).status == Status.APROVADO
        assert gateway.consultar_status(recusado).status == Status.RECUSADO
        assert gateway.consultar_id_transacao(aprovado) == f"tr_falso_{aprovado.pk}"
        assert gateway.consultar_id_transacao(recusado) == ""

    def test_rateio_que_nao_soma_o_valor_e_recusado(self):
        pagamento = self._pagamento(Meio.PIX)
        partes = partes_para_gateway(pagamento.rateio)[:1]

        with pytest.raises(CobrancaFalhou):
            GatewayFalso().criar_cobranca(
                pagamento,
                "",
                expira_em=None,
                rateio=partes,
                comprador=comprador_do_pedido(pagamento.pedido),
            )

    def test_cobranca_sem_dados_do_comprador_e_recusada(self):
        pagamento = self._pagamento(Meio.PIX)
        comprador = replace(comprador_do_pedido(pagamento.pedido), documento="")

        with pytest.raises(CobrancaFalhou, match="documento"):
            GatewayFalso().criar_cobranca(
                pagamento,
                "",
                expira_em=None,
                rateio=partes_para_gateway(pagamento.rateio),
                comprador=comprador,
            )

    def test_pix_pendente_e_retomavel(self):
        pagamento = self._pagamento(Meio.PIX, id_externo="cob_falso_1_pendente")

        cobranca = GatewayFalso().recuperar_cobranca(pagamento)

        assert cobranca.id_externo == "cob_falso_1_pendente"
        assert cobranca.pix_copia_e_cola
        assert cobranca.url_simulacao == reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        )


class TestWebhook:
    def _post(self, client, dados, *, assinatura=None):
        corpo = json.dumps(dados).encode()
        return client.post(
            URL_WEBHOOK,
            data=corpo,
            content_type="application/json",
            **{CABECALHO_ASSINATURA: assinatura or assinar(corpo)},
        )

    def test_aprovacao_de_cobranca(self, client):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())

        response = self._post(client, payload_de_cobranca(pagamento, Status.APROVADO))

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.id_transacao_externo == f"tr_falso_{pagamento.pk}"
        assert pagamento.lancamentos.count() == 2

    def test_estorno_parcial_registra_o_estorno_e_continua_aprovado(self, client):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())
        self._post(client, payload_de_cobranca(pagamento, Status.APROVADO))

        response = self._post(
            client,
            payload_de_cobranca(pagamento, Status.APROVADO, estorno=("re_1", 4000)),
        )

        assert response.status_code == HTTPStatus.OK
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO
        assert pagamento.estornos.get().centavos == 4000
        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 6000

    def test_estorno_total_com_id(self, client):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())
        self._post(client, payload_de_cobranca(pagamento, Status.APROVADO))

        self._post(
            client,
            payload_de_cobranca(pagamento, Status.ESTORNADO, estorno=("re_1", 10000)),
        )

        pagamento.refresh_from_db()
        assert pagamento.status == Status.ESTORNADO
        assert list(pagamento.estornos.values_list("id_externo", "centavos")) == [
            ("re_1", 10000)
        ]
        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 0

    def test_assinatura_invalida(self, client):
        response = self._post(client, {"assunto": "cobranca"}, assinatura="errada")

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_payload_malformado(self, client):
        response = self._post(client, {"assunto": "cobranca"})

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_evento_de_recebedor_atualiza_a_conta(self, client):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.PENDENTE)

        response = self._post(
            client,
            {
                "assunto": Assunto.RECEBEDOR,
                "id_recebedor": conta.id_externo,
                "situacao": SituacaoRecebedor.ATIVA,
            },
        )

        assert response.status_code == HTTPStatus.OK
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.ATIVA

    def test_evento_de_repasse_atualiza_o_repasse(self, client):
        conta = ContaRecebimentoFactory()
        repasse = Repasse.objects.create(
            usuario=conta.usuario,
            provedor="falso",
            centavos=100,
            id_externo="rep_1",
            chave="k",
        )

        self._post(
            client,
            {
                "assunto": Assunto.REPASSE,
                "id_repasse": "rep_1",
                "status": StatusRepasse.CONCLUIDO,
            },
        )

        repasse.refresh_from_db()
        assert repasse.status == StatusRepasse.CONCLUIDO


class TestSimulacao:
    def test_aprovar_pix_pelo_simulador(self, client):
        pagamento = PagamentoFactory(
            pedido=PedidoComItemFactory(), id_externo="cob_falso_9_pendente"
        )
        client.force_login(pagamento.pedido.usuario)
        url = reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        )

        assert client.get(url).status_code == HTTPStatus.OK
        response = client.post(url, {"acao": "aprovar"})

        assert response.url == reverse(
            "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
        )
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    def test_recusar_pix_pelo_simulador(self, client):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())
        client.force_login(pagamento.pedido.usuario)
        url = reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        )

        client.post(url, {"acao": "recusar"})

        pagamento.refresh_from_db()
        assert pagamento.status == Status.RECUSADO

    def test_simulador_de_pagamento_alheio_da_404(self, client):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())
        client.force_login(UsuarioFactory())
        url = reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        )

        assert client.post(url, {"acao": "aprovar"}).status_code == HTTPStatus.NOT_FOUND

    def test_simulador_sem_gateway_falso_registrado_da_404(self, client, monkeypatch):
        pagamento = PagamentoFactory(pedido=PedidoComItemFactory())
        client.force_login(pagamento.pedido.usuario)
        monkeypatch.delitem(gateways.GATEWAYS, "falso")
        url = reverse(
            "pagamentos:gateway_falso_cobranca", kwargs={"pagamento_pk": pagamento.pk}
        )

        assert client.get(url).status_code == HTTPStatus.NOT_FOUND

    def test_aprovar_identidade_pelo_simulador(self, client):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.PENDENTE)
        client.force_login(conta.usuario)
        url = reverse(
            "pagamentos:gateway_falso_recebedor",
            kwargs={"id_recebedor": conta.id_externo},
        )

        assert client.get(url).status_code == HTTPStatus.OK
        response = client.post(url, {"acao": "aprovar"})

        assert response.url == reverse("recebimentos:conta")
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.ATIVA

    def test_identidade_de_outro_usuario_da_404(self, client):
        conta = ContaRecebimentoFactory()
        client.force_login(UsuarioFactory())
        url = reverse(
            "pagamentos:gateway_falso_recebedor",
            kwargs={"id_recebedor": conta.id_externo},
        )

        assert client.post(url, {"acao": "aprovar"}).status_code == HTTPStatus.NOT_FOUND
        assert ContaRecebimento.objects.get().situacao == SituacaoRecebedor.ATIVA
