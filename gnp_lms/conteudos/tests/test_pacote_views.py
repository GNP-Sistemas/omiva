from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import CarrinhoItem
from gnp_lms.vendas.models import Carrinho

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


class TestPacoteCrud:
    def test_usuario_sem_permissao_nao_acessa_listagem(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(reverse("conteudos:pacote_listar_admin"))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_usuario_com_permissao_view_acessa_listagem(self, client):
        usuario = UsuarioFactory()
        usuario.user_permissions.add(Permission.objects.get(codename="view_pacote"))
        pacote = PacoteFactory()
        client.force_login(usuario)

        response = client.get(reverse("conteudos:pacote_listar_admin"))

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["pacotes"]) == [pacote]

    def test_cria_pacote_com_modulos_e_arquivos(self, admin_client):
        modulo = ModuloFactory()
        arquivo = ArquivoFactory()

        response = admin_client.post(
            reverse("conteudos:pacote_criar"),
            {
                "nome": "Pacote completo",
                "descricao": "Tudo junto",
                "preco": "150.00",
                "ativo": "on",
                "modulos": [modulo.pk],
                "arquivos": [arquivo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        pacote = Pacote.objects.get(nome="Pacote completo")
        assert pacote.preco == Decimal("150.00")
        assert list(pacote.modulos.all()) == [modulo]
        assert list(pacote.arquivos.all()) == [arquivo]

    def test_nao_cria_pacote_vazio(self, admin_client):
        response = admin_client.post(
            reverse("conteudos:pacote_criar"),
            {"nome": "Vazio", "descricao": "Nada", "preco": "10.00"},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].non_field_errors()
        assert not Pacote.objects.filter(nome="Vazio").exists()

    def test_atualiza_itens_do_pacote(self, admin_client):
        modulo_antigo = ModuloFactory()
        modulo_novo = ModuloFactory()
        pacote = PacoteFactory()
        pacote.modulos.add(modulo_antigo)
        url = reverse("conteudos:pacote_atualizar", kwargs={"pk": pacote.pk})

        get = admin_client.get(url)
        assert list(get.context["form"].initial["modulos"]) == [modulo_antigo]

        response = admin_client.post(
            url,
            {
                "nome": pacote.nome,
                "descricao": pacote.descricao,
                "preco": "20.00",
                "modulos": [modulo_novo.pk],
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        pacote.refresh_from_db()
        assert pacote.ativo is False
        assert list(pacote.modulos.all()) == [modulo_novo]

    def test_exclui_pacote(self, admin_client):
        pacote = PacoteFactory()

        response = admin_client.post(
            reverse("conteudos:pacote_excluir", kwargs={"pk": pacote.pk})
        )

        assert response.status_code == HTTPStatus.FOUND
        assert not Pacote.objects.filter(pk=pacote.pk).exists()

    def test_exclusao_de_pacote_referenciado_mostra_erro(self, admin_client):
        pacote = PacoteFactory()
        carrinho = Carrinho.objects.create()
        CarrinhoItem.objects.create(carrinho=carrinho, pacote=pacote, preco=10)

        response = admin_client.post(
            reverse("conteudos:pacote_excluir", kwargs={"pk": pacote.pk}),
            follow=True,
        )

        assert response.status_code == HTTPStatus.OK
        assert Pacote.objects.filter(pk=pacote.pk).exists()
        assert "não pode ser excluído" in response.content.decode()

    def test_navbar_de_staff_tem_link_de_pacotes(self, admin_client):
        response = admin_client.get(reverse("paginas:home"))

        assert reverse("conteudos:pacote_listar_admin") in response.content.decode()
