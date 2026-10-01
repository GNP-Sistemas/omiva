from __future__ import annotations

from http import HTTPStatus

import pytest
from django.urls import reverse

from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

MODELOS_CADASTRO = [
    ("conteudos:aula_listar_admin", "conteudos:aula_criar"),
    ("conteudos:modulo_listar_admin", "conteudos:modulo_criar"),
    ("conteudos:arquivo_listar_admin", "conteudos:arquivo_criar"),
    ("vendas:cupom_listar_admin", "vendas:cupom_criar"),
    ("vendas:promocao_listar_admin", "vendas:promocao_criar"),
]


def _href(nome_url):
    return f'href="{reverse(nome_url)}"'


class TestNavbarCadastros:
    def test_staff_ve_um_item_por_modelo_apontando_para_listagem(self, client):
        client.force_login(UsuarioFactory(is_staff=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        for listar, criar in MODELOS_CADASTRO:
            assert _href(listar) in conteudo
            assert _href(criar) not in conteudo
        assert _href("vendas:pedido_admin_criar") in conteudo

    def test_usuario_comum_nao_ve_menu_cadastros(self, client):
        client.force_login(UsuarioFactory())

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert "Cadastros" not in conteudo
        for listar, _criar in MODELOS_CADASTRO:
            assert _href(listar) not in conteudo


class TestListagemAdminBotaoNovo:
    @pytest.mark.parametrize(("listar", "criar"), MODELOS_CADASTRO)
    def test_listagem_tem_botao_para_cadastro(self, client, listar, criar):
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.get(reverse(listar))

        assert response.status_code == HTTPStatus.OK
        assert _href(criar) in response.content.decode()
