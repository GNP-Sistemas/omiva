"""Aba "Pagamentos" do painel de configurações: gateway padrão escolhido
pela equipe (não pelo .env), com a contagem de produtores com conta e a
confirmação ao trocar."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.urls import reverse

from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.models import ContaRecebimento
from omiva.pagamentos import gateways
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.gateways import provedor_padrao
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = reverse("core:configuracoes")


class GatewayNovo(GatewayFalso):
    provedor = "novo"
    nome = "Gateway novo"


class GatewaySemSegredo(GatewayFalso):
    provedor = "sem_segredo"
    nome = "Gateway sem segredo"

    @classmethod
    def configuracao_pendente(cls):
        return ["SEM_SEGREDO_CHAVE"]


@pytest.fixture
def superusuario(client):
    usuario = UsuarioFactory(is_staff=True, is_superuser=True)
    client.force_login(usuario)
    return usuario


@pytest.fixture
def gateway_novo(monkeypatch):
    modulo = "omiva.pagamentos.tests.test_configuracoes"
    monkeypatch.setitem(gateways.GATEWAYS, "novo", f"{modulo}.GatewayNovo")
    monkeypatch.setitem(gateways.GATEWAYS, "sem_segredo", f"{modulo}.GatewaySemSegredo")


def _dados(**alteracoes):
    dados = {
        "gateway_padrao": "falso",
        "taxa_percentual": "9.90",
        "taxa_fixa": "1.99",
        "juros_mensal": "2.99",
        "valor_minimo_parcela": "5.00",
        "taxa_saque": "0.00",
        "saque_minimo": "10.00",
    }
    dados.update(alteracoes)
    return {"aba": "pagamentos", **{f"pagamentos-{c}": v for c, v in dados.items()}}


def _form(response):
    return next(
        item["form"]
        for item in response.context["abas"]
        if item["aba"].slug == "pagamentos"
    )


class TestAbaPagamentos:
    def test_lista_os_gateways_disponiveis_com_a_contagem(
        self, client, superusuario, gateway_novo
    ):
        ProdutorFactory()
        ProdutorFactory(conta_recebimento=False)

        response = client.get(URL, {"aba": "pagamentos"})

        escolhas = dict(_form(response).fields["gateway_padrao"].choices)
        assert escolhas == {
            "": "Nenhum (nada fica à venda)",
            "falso": "Gateway falso (só desenvolvimento): 1 de 2 produtores com conta de recebimento",
            "novo": "Gateway novo: 0 de 2 produtores com conta de recebimento",
        }

    def test_salva_as_taxas(self, client, superusuario):
        response = client.post(
            URL, _dados(taxa_percentual="5.50", taxa_saque="3.67", saque_minimo="20.00")
        )

        assert response.status_code == HTTPStatus.FOUND
        configuracao = ConfiguracaoPagamentos.carregar()
        assert configuracao.taxa_percentual == Decimal("5.50")
        assert configuracao.taxa_saque == Decimal("3.67")
        assert configuracao.saque_minimo == Decimal("20.00")

    @pytest.mark.parametrize("minimo", ["3.67", "2.00"])
    def test_saque_minimo_nao_pode_ficar_ate_a_taxa(self, client, superusuario, minimo):
        response = client.post(URL, _dados(taxa_saque="3.67", saque_minimo=minimo))

        assert response.status_code == HTTPStatus.OK
        assert "saque_minimo" in _form(response).errors
        assert ConfiguracaoPagamentos.carregar().saque_minimo == Decimal("10.00")

    def test_trocar_o_gateway_sem_confirmar_e_recusado(
        self, client, superusuario, gateway_novo
    ):
        response = client.post(URL, _dados(gateway_padrao="novo"))

        assert response.status_code == HTTPStatus.OK
        assert "confirmar_troca" in _form(response).errors
        assert provedor_padrao() == "falso"

    def test_trocar_confirmando_cria_as_contas_no_gateway_novo(
        self, client, superusuario, gateway_novo, django_capture_on_commit_callbacks
    ):
        produtores = [ProdutorFactory(), ProdutorFactory()]

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                URL, _dados(gateway_padrao="novo", confirmar_troca="on")
            )

        assert response.status_code == HTTPStatus.FOUND
        assert provedor_padrao() == "novo"
        for produtor in produtores:
            conta = ContaRecebimento.objects.get(
                usuario=produtor.usuario, provedor="novo"
            )
            assert conta.situacao == "pendente"

    def test_escolher_o_primeiro_gateway_nao_pede_confirmacao(
        self, client, superusuario, django_capture_on_commit_callbacks
    ):
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )
        produtor = ProdutorFactory(conta_recebimento=False)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(URL, _dados(gateway_padrao="falso"))

        assert response.status_code == HTTPStatus.FOUND
        assert provedor_padrao() == "falso"
        assert ContaRecebimento.objects.filter(usuario=produtor.usuario).exists()

    def test_tirar_o_gateway_pede_confirmacao(self, client, superusuario):
        response = client.post(URL, _dados(gateway_padrao=""))

        assert "confirmar_troca" in _form(response).errors

        client.post(URL, _dados(gateway_padrao="", confirmar_troca="on"))

        assert provedor_padrao() == ""

    def test_gateway_com_configuracao_pendente_nao_e_aceito(
        self, client, superusuario, gateway_novo
    ):
        response = client.post(
            URL, _dados(gateway_padrao="sem_segredo", confirmar_troca="on")
        )

        assert "gateway_padrao" in _form(response).errors
        assert provedor_padrao() == "falso"


class TestProvedorPadrao:
    def test_gateway_que_saiu_do_registro_desliga_as_vendas(self, monkeypatch, caplog):
        monkeypatch.delitem(gateways.GATEWAYS, "falso")

        assert provedor_padrao() == ""
        assert "não está registrado" in caplog.text
