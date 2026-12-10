from __future__ import annotations


import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

SECOES_DA_EQUIPE = {
    "view_usuario": "equipe:usuarios",
    "view_produtor": "equipe:produtores",
    "view_produto": "equipe:produtos",
    "view_divergenciasaldo": "equipe:divergencias",
    "view_contarecebimento": "equipe:contas_recusadas",
}
AREA_DO_PRODUTOR = "produtor_painel:painel"


def _href(nome_url):
    return f'href="{reverse(nome_url)}"'


def _com_permissoes(usuario, *codenames):
    usuario.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return usuario


class TestNavbarEquipe:
    """O menu "Cadastros" virou "Equipe" (#11): aparece para quem é da
    equipe, com as seções que as permissões dele abrem."""

    def test_usuario_comum_nao_ve_o_menu(self, client):
        client.force_login(UsuarioFactory())

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert ">Equipe<" not in conteudo
        assert _href("equipe:painel") not in conteudo

    def test_staff_sem_permissao_ve_so_o_painel(self, client):
        client.force_login(UsuarioFactory(is_staff=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert ">Equipe<" in conteudo
        assert _href("equipe:painel") in conteudo
        for rota in SECOES_DA_EQUIPE.values():
            assert _href(rota) not in conteudo

    def test_cada_secao_aparece_com_a_permissao_dela(self, client):
        staff = _com_permissoes(UsuarioFactory(is_staff=True), "view_produto")
        client.force_login(staff)

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href("equipe:produtos") in conteudo
        assert _href("equipe:usuarios") not in conteudo

    def test_superusuario_ve_todas_as_secoes(self, client):
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        for rota in SECOES_DA_EQUIPE.values():
            assert _href(rota) in conteudo
        assert "Cadastros" not in conteudo

    def test_cupons_nao_estao_no_menu_da_staff(self, client):
        """Todo cupom é de um produtor (#5): a staff os vê só no admin."""
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href("admin:vendas_cupom_changelist") not in conteudo


class TestNavbarAreaDoProdutor:
    def test_produtor_ve_o_link_da_area(self, client):
        client.force_login(ProdutorFactory().usuario)

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(AREA_DO_PRODUTOR) in conteudo

    def test_quem_nao_e_produtor_nao_ve_o_link(self, client):
        client.force_login(UsuarioFactory())

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(AREA_DO_PRODUTOR) not in conteudo
