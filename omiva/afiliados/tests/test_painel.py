from __future__ import annotations

from http import HTTPStatus

import pytest
from django.urls import reverse

from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.financeiro.tests.factories import vender
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = reverse("afiliados:painel")


class TestPainelDoAfiliado:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(URL)

        assert response.status_code == HTTPStatus.FOUND
        assert "/contas/" in response.url

    def test_sem_afiliacoes(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(URL)

        assert response.status_code == HTTPStatus.OK
        assert "Você ainda não se afiliou a nenhum produto." in (
            response.content.decode()
        )

    def test_mostra_as_comissoes_sem_dados_do_comprador(self, client):
        afiliacao = AfiliacaoFactory()
        venda = vender(
            afiliacao.produto,
            afiliacao=afiliacao,
            comprador_nome="Carla Compradora",
            comprador_email="carla@exemplo.com",
        )
        client.force_login(afiliacao.usuario)

        response = client.get(URL)

        html = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert [c.pk for c in response.context["comissoes"]] == [venda.pk]
        assert f"#{venda.pedido_id}" in html
        assert afiliacao.produto.nome in html
        assert "Carla Compradora" not in html
        assert "carla@exemplo.com" not in html
        assert venda.pedido.comprador_cpf not in html
        assert response.context["saldo"].a_liberar_centavos == (
            venda.rateio.afiliado_centavos
        )
        assert 'aria-current="page"><i class="bi bi-graph-up me-2"></i>Painel' in html

    def test_nao_mostra_comissoes_de_outro_afiliado(self, client):
        afiliacao = AfiliacaoFactory()
        outra = AfiliacaoFactory(produto=afiliacao.produto)
        vender(afiliacao.produto, afiliacao=outra)
        client.force_login(afiliacao.usuario)

        response = client.get(URL)

        assert list(response.context["comissoes"]) == []
        assert response.context["resumo"].total.vendas == 0
        assert response.context["saldo"].total_centavos == 0

    def test_fica_na_area_do_afiliado(self, client):
        """#31: layout próprio, com o Painel destacado no menu lateral."""
        client.force_login(UsuarioFactory())

        response = client.get(URL)

        assert "afiliados/afiliado_base.html" in [t.name for t in response.templates]
        assert 'aria-current="page"><i class="bi bi-graph-up' in response.text
