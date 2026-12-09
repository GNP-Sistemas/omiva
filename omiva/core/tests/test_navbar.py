from __future__ import annotations


import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

PRODUTOS_NO_ADMIN = "admin:conteudos_produto_changelist"
AREA_DO_PRODUTOR = "produtor_painel:painel"


def _href(nome_url):
    return f'href="{reverse(nome_url)}"'


class TestNavbarCadastros:
    def test_staff_sem_permissao_nao_ve_menu_cadastros(self, client):
        client.force_login(UsuarioFactory(is_staff=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert "Cadastros" not in conteudo

    def test_cupons_nao_estao_no_menu_da_staff(self, client):
        """Todo cupom é de um produtor (#5): a staff os vê só no admin."""
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert "Cadastros" in conteudo
        assert _href("admin:vendas_cupom_changelist") not in conteudo

    def test_usuario_comum_nao_ve_menu_cadastros(self, client):
        client.force_login(UsuarioFactory())

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert "Cadastros" not in conteudo
        assert _href(PRODUTOS_NO_ADMIN) not in conteudo

    def test_produtos_levam_ao_admin_para_staff_com_permissao(self, client):
        staff = UsuarioFactory(is_staff=True)
        staff.user_permissions.add(
            Permission.objects.get(
                codename="view_produto", content_type__app_label="conteudos"
            )
        )
        client.force_login(staff)

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(PRODUTOS_NO_ADMIN) in conteudo

    def test_staff_sem_permissao_nao_ve_produtos(self, client):
        client.force_login(UsuarioFactory(is_staff=True))

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(PRODUTOS_NO_ADMIN) not in conteudo


class TestNavbarAreaDoProdutor:
    def test_produtor_ve_o_link_da_area(self, client):
        client.force_login(ProdutorFactory().usuario)

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(AREA_DO_PRODUTOR) in conteudo

    def test_quem_nao_e_produtor_nao_ve_o_link(self, client):
        client.force_login(UsuarioFactory())

        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert _href(AREA_DO_PRODUTOR) not in conteudo
