"""Checkout vindo do adaptador (#6): meio e parcelas, formulário de cartão
com o JS de tokenização do gateway, CSP estendida só nas páginas de
pagamento e o rateio gravado junto com o Pagamento."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.services import OpcaoParcelamento
from omiva.pagamentos.gateways import Capacidades
from omiva.pagamentos.gateways import ConfigCheckout
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways import TipoCheckout
from omiva.pagamentos.gateways.falso import TOKEN_RECUSADO
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.views import com_csp_do_checkout
from omiva.vendas.tests.factories import PedidoComItemFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


class GatewayComOrigens(GatewayFalso):
    """Como um gateway de verdade: o cartão carrega JS de fora."""

    def config_checkout(self, meio):
        if meio == Meio.CARTAO:
            return ConfigCheckout(
                tipo=TipoCheckout.CARTAO,
                origens_csp={
                    "script-src": ("https://js.gateway.test",),
                    "connect-src": ("https://api.gateway.test",),
                },
                scripts=("https://js.gateway.test/v1/tokeniza.js",),
                chave_publica="pk_publica",
            )
        return super().config_checkout(meio)


class GatewaySoPix(GatewayFalso):
    capacidades = Capacidades(
        split_n_recebedores=True,
        repasse_controlado=True,
        meios=frozenset({Meio.PIX}),
        valor_minimo_centavos=100,
    )


def _url(pedido):
    return reverse("pagamentos:pagamento_iniciar", kwargs={"pedido_pk": pedido.pk})


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def pedido(client):
    pedido = PedidoComItemFactory(preco=Decimal("100.00"))
    client.force_login(pedido.usuario)
    return pedido


class TestPix:
    def test_sem_meio_no_post_e_pix_e_mostra_o_copia_e_cola(self, client, pedido):
        response = client.post(_url(pedido))

        assert response.status_code == HTTPStatus.OK
        html = response.content.decode()
        assert "Pix copia e cola" in html
        assert "Simular o pagamento" in html
        pagamento = Pagamento.objects.get()
        assert (pagamento.meio, pagamento.parcelas, pagamento.valor) == (
            "pix",
            1,
            Decimal("100.00"),
        )

    def test_pix_com_parcelas_e_recusado(self, client, pedido):
        response = client.post(_url(pedido), {"meio": "pix", "parcelas": "3"})

        assert response.status_code == HTTPStatus.FOUND
        assert "Escolha um meio de pagamento válido." in _mensagens(response)
        assert not Pagamento.objects.exists()


class TestCartao:
    def test_sem_token_mostra_o_formulario_com_as_parcelas(self, client, pedido):
        response = client.post(_url(pedido), {"meio": "cartao"})

        assert response.status_code == HTTPStatus.OK
        assert "pagamentos/pagamento_checkout_cartao.html" in [
            t.name for t in response.templates
        ]
        opcoes = response.context["opcoes_parcelas"]
        assert [o.parcelas for o in opcoes] == list(range(1, 13))
        assert opcoes[0] == OpcaoParcelamento(
            parcelas=1,
            valor_parcela=Decimal("100.00"),
            total=Decimal("100.00"),
            com_juros=False,
        )
        assert opcoes[11].total == Decimal("120.48")
        assert opcoes[11].valor_parcela == Decimal("10.04")
        html = response.content.decode()
        assert "tokenizacao_falsa" in html
        # Os campos do cartão nunca têm name: não chegam ao servidor.
        assert 'data-cartao="numero"' in html
        assert 'name="numero"' not in html
        assert not Pagamento.objects.exists()

    def test_com_token_cobra_parcelado_com_juros(self, client, pedido):
        response = client.post(
            _url(pedido),
            {"meio": "cartao", "parcelas": "12", "token_cartao": "tok_falso_4242"},
        )

        pagamento = Pagamento.objects.get()
        assert response.url == reverse(
            "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
        )
        assert (pagamento.meio, pagamento.parcelas) == ("cartao", 12)
        assert pagamento.valor == Decimal("120.48")
        rateio = pagamento.rateio
        assert (
            rateio.juros_centavos,
            rateio.produtor_centavos,
            rateio.plataforma_centavos,
        ) == (
            2048,
            8811,
            3237,
        )

    def test_retorno_aprova_o_cartao_aprovado(self, client, pedido):
        response = client.post(
            _url(pedido), {"meio": "cartao", "token_cartao": "tok_falso_4242"}
        )

        retorno = client.get(response.url)

        assert "Pagamento aprovado!" in retorno.content.decode()
        assert Pagamento.objects.get().status == Status.APROVADO

    def test_retorno_mostra_o_cartao_recusado(self, client, pedido):
        response = client.post(
            _url(pedido), {"meio": "cartao", "token_cartao": TOKEN_RECUSADO}
        )

        client.get(response.url)

        assert Pagamento.objects.get().status == Status.RECUSADO

    @pytest.mark.parametrize("parcelas", ["0", "13", "x"])
    def test_parcelas_invalidas(self, client, pedido, parcelas):
        response = client.post(_url(pedido), {"meio": "cartao", "parcelas": parcelas})

        assert "Escolha um meio de pagamento válido." in _mensagens(response)

    def test_meio_que_o_gateway_nao_aceita(self, client, pedido):
        with patch("omiva.pagamentos.views.obter_gateway", return_value=GatewaySoPix()):
            response = client.post(_url(pedido), {"meio": "cartao"})

        assert "Escolha um meio de pagamento válido." in _mensagens(response)

    def test_boleto_nao_e_oferecido_no_checkout(self, client, pedido):
        response = client.post(_url(pedido), {"meio": "boleto"})

        assert "Escolha um meio de pagamento válido." in _mensagens(response)


class TestRateioNoCheckout:
    def test_valor_abaixo_do_minimo_do_gateway(self, client):
        pedido = PedidoComItemFactory(preco=Decimal("100.00"))
        client.force_login(pedido.usuario)
        gateway = GatewayFalso()
        gateway.capacidades = Capacidades(
            split_n_recebedores=True,
            repasse_controlado=True,
            meios=frozenset({Meio.PIX}),
            valor_minimo_centavos=20000,
        )

        with patch("omiva.pagamentos.views.obter_gateway", return_value=gateway):
            response = client.post(_url(pedido))

        assert "abaixo do mínimo" in _mensagens(response)[0]
        assert not Pagamento.objects.exists()

    def test_valor_que_nao_cobre_as_taxas(self, client):
        pedido = PedidoComItemFactory(preco=Decimal("2.00"))
        client.force_login(pedido.usuario)

        response = client.post(_url(pedido))

        assert "Não foi possível calcular o pagamento deste pedido." in _mensagens(
            response
        )

    def test_taxas_do_painel_valem_para_o_proximo_pagamento(self, client, pedido):
        configuracao = ConfiguracaoPagamentos.carregar()
        configuracao.taxa_percentual = Decimal("5.00")
        configuracao.taxa_fixa = Decimal("1.00")
        configuracao.save()

        client.post(_url(pedido))

        rateio = Pagamento.objects.get().rateio
        assert (rateio.plataforma_centavos, rateio.produtor_centavos) == (600, 9400)
        assert rateio.taxa_percentual == Decimal("5.00")
        assert rateio.taxa_fixa_centavos == 100


class TestCsp:
    def test_formulario_de_cartao_estende_a_csp_so_nele(self, client, pedido, settings):
        settings.SECURE_CSP = {
            "default-src": ["'self'"],
            "script-src": ["'self'"],
        }
        settings.SECURE_CSP_REPORT_ONLY = {}

        with patch(
            "omiva.pagamentos.views.obter_gateway", return_value=GatewayComOrigens()
        ):
            response = client.post(_url(pedido), {"meio": "cartao"})
        pedido_pagina = client.get(
            reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})
        )

        politica = response.headers["Content-Security-Policy"]
        assert "script-src 'self' https://js.gateway.test" in politica
        assert "connect-src https://api.gateway.test" in politica
        assert (
            'src="https://js.gateway.test/v1/tokeniza.js"' in response.content.decode()
        )
        assert 'data-chave-publica="pk_publica"' in response.content.decode()
        assert "js.gateway.test" not in pedido_pagina.headers["Content-Security-Policy"]

    def test_respeita_o_modo_da_csp(self, settings):
        settings.SECURE_CSP = {}
        settings.SECURE_CSP_REPORT_ONLY = {"script-src": ["'self'"]}
        config = GatewayComOrigens().config_checkout(Meio.CARTAO)

        class Resposta:
            pass

        response = com_csp_do_checkout(Resposta(), config)

        assert not hasattr(response, "_csp_config")
        assert response._csp_ro_config["script-src"] == [
            "'self'",
            "https://js.gateway.test",
        ]
        # A política global não é alterada.
        assert settings.SECURE_CSP_REPORT_ONLY == {"script-src": ["'self'"]}


class TestPaginaDoPedido:
    def test_oferece_os_meios_do_gateway(self, client, pedido):
        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})

        html = client.get(url).content.decode()

        assert 'name="meio" value="pix"' in html
        assert 'name="meio" value="cartao"' in html

    def test_sem_gateway_padrao_mostra_so_pagar_agora(self, client, pedido):
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )
        url = reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk})

        html = client.get(url).content.decode()

        assert 'name="meio"' not in html
        assert "Pagar agora" in html
