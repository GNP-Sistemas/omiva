"""Lista e perfil de usuários no painel da equipe (/equipe/usuarios/),
que vieram de /usuarios/listar/ (#11)."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import PedidoHistorico
from omiva.vendas.tests.factories import PedidoFactory

if TYPE_CHECKING:
    from omiva.usuarios.models import Usuario

pytestmark = pytest.mark.django_db


def _aulas_liberadas(usuario, quantidade=1):
    """Aulas de cursos que o usuário possui."""
    aulas = AulaFactory.create_batch(quantidade)
    for aula in aulas:
        ProdutoUsuarioFactory(usuario=usuario, produto=aula.modulo.produto)
    return aulas


def _com_permissao(usuario: Usuario, *codenames: str) -> Usuario:
    """Põe o usuário na equipe com as permissões (o painel exige is_staff)."""
    usuario.is_staff = True
    usuario.save(update_fields=["is_staff"])
    usuario.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return usuario


class TestUsuarioListarView:
    url = reverse("equipe:usuarios")

    def test_anonimo_redireciona_para_login(self, client):
        response = client.get(self.url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{reverse(settings.LOGIN_URL)}?next={self.url}"

    def test_sem_permissao_recebe_403(self, user: Usuario, client):
        client.force_login(user)

        assert client.get(self.url).status_code == HTTPStatus.FORBIDDEN

    def test_com_permissao_lista_mais_recentes_primeiro(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))
        novo = UsuarioFactory.create()

        response = client.get(self.url)

        assert response.status_code == HTTPStatus.OK
        assert list(response.context["usuarios"]) == [novo, user]
        conteudo = response.content.decode()
        assert reverse("equipe:usuario", args=[novo.pk]) in conteudo

    @pytest.mark.parametrize("busca", ["fulano", "FULANO@exemplo"])
    def test_busca_por_nome_ou_email(self, user: Usuario, client, busca: str):
        client.force_login(_com_permissao(user, "view_usuario"))
        por_nome = UsuarioFactory.create(nome_completo="Fulano de Tal", email="a@b.com")
        por_email = UsuarioFactory.create(
            nome_completo="Beltrano", email="fulano@exemplo.com"
        )

        response = client.get(self.url, {"q": busca})

        esperado = {por_nome, por_email} if busca == "fulano" else {por_email}
        assert set(response.context["usuarios"]) == esperado
        assert f'value="{busca}"' in response.content.decode()

    def test_busca_sem_resultado_mostra_estado_vazio(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))

        response = client.get(self.url, {"q": "ninguem-com-esse-nome"})

        assert "Nenhum usuário encontrado." in response.content.decode()

    def test_paginacao_preserva_a_busca(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))
        UsuarioFactory.create_batch(26, nome_completo="Aluno Teste")

        primeira = client.get(self.url, {"q": "aluno"})
        segunda = client.get(self.url, {"q": "aluno", "page": 2})

        assert len(primeira.context["usuarios"]) == 25  # noqa: PLR2004
        assert "?q=aluno&amp;page=2" in primeira.content.decode()
        assert len(segunda.context["usuarios"]) == 1

    def test_numero_de_consultas_nao_cresce_com_usuarios(
        self, user: Usuario, client, django_assert_max_num_queries
    ):
        client.force_login(_com_permissao(user, "view_usuario"))
        # Aquece os caches da primeira requisição (sessão, ContentType etc.).
        client.get(self.url)

        def consultas_com(quantidade: int) -> int:
            UsuarioFactory.create_batch(quantidade)
            with CaptureQueriesContext(connection) as consultas:
                response = client.get(self.url)
            assert response.status_code == HTTPStatus.OK
            return len(consultas)

        assert consultas_com(1) == consultas_com(20)
        with django_assert_max_num_queries(12):
            client.get(self.url)


class TestUsuarioDetalharView:
    def _url(self, usuario: Usuario) -> str:
        return reverse("equipe:usuario", args=[usuario.pk])

    def test_anonimo_redireciona_para_login(self, user: Usuario, client):
        response = client.get(self._url(user))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse(settings.LOGIN_URL))

    def test_sem_permissao_recebe_403(self, user: Usuario, client):
        client.force_login(user)

        assert client.get(self._url(UsuarioFactory.create())).status_code == (
            HTTPStatus.FORBIDDEN
        )

    def test_usuario_inexistente_recebe_404(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))

        response = client.get(reverse("equipe:usuario", args=[0]))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_mostra_dados_do_usuario_consultado(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))
        PedidoFactory.create(usuario=user)
        consultado = UsuarioFactory.create()
        [aula] = _aulas_liberadas(consultado)
        pedido = PedidoFactory.create(usuario=consultado)

        response = client.get(self._url(consultado))

        assert response.status_code == HTTPStatus.OK
        assert response.context["usuario"] == consultado
        assert response.context["pedidos_recentes"] == [pedido]
        assert response.context["continuar_estudando"] == [aula]
        conteudo = response.content.decode()
        assert consultado.email in conteudo
        assert reverse("equipe:usuarios") in conteudo

    def test_mostra_o_progresso_por_curso_do_usuario_consultado(
        self, user: Usuario, client
    ):
        client.force_login(_com_permissao(user, "view_usuario"))
        consultado = UsuarioFactory.create()
        [aula] = _aulas_liberadas(consultado)

        response = client.get(self._url(consultado))

        conteudo = response.content.decode()
        assert "Progresso por curso" in conteudo
        assert aula.modulo.produto.nome in conteudo
        assert "0 de 1 aula concluída" in conteudo

    def test_nao_mostra_acoes_da_conta(self, user: Usuario, client):
        client.force_login(_com_permissao(user, "view_usuario"))
        consultado = UsuarioFactory.create()
        [aula] = _aulas_liberadas(consultado)
        PedidoFactory.create(usuario=consultado)

        conteudo = client.get(self._url(consultado)).content.decode()

        for url in (
            reverse("meu_perfil_editar"),
            reverse("account_email"),
            reverse("mfa_index"),
            reverse("conteudos:aula_usuario_estudar", args=[aula.pk]),
        ):
            assert f'href="{url}"' not in conteudo
        # "Meus conteúdos" e "Meus pedidos" também ficam no navbar; no corpo
        # do perfil só aparecem como "Ver todas"/"Ver todos".
        assert "Ver todas" not in conteudo
        assert "Ver todos" not in conteudo

    def test_link_do_pedido_so_com_permissao_de_pedidos(self, user: Usuario, client):
        _com_permissao(user, "view_usuario")
        client.force_login(user)
        consultado = UsuarioFactory.create()
        pedido = PedidoFactory.create(usuario=consultado)
        url_pedido = reverse("vendas:pedido_detalhar", args=[pedido.pk])

        sem_permissao = client.get(self._url(consultado)).content.decode()
        _com_permissao(user, "view_pedido")
        client.force_login(user)  # descarta o cache de permissões
        com_permissao = client.get(self._url(consultado)).content.decode()

        assert url_pedido not in sem_permissao
        assert f"#{pedido.pk}" in sem_permissao
        assert url_pedido in com_permissao
        assert client.get(url_pedido).status_code == HTTPStatus.OK

    def test_numero_de_consultas_nao_cresce_com_aulas_e_pedidos(
        self, user: Usuario, client
    ):
        client.force_login(_com_permissao(user, "view_usuario"))
        consultado = UsuarioFactory.create()
        client.get(self._url(consultado))

        def consultas_com(quantidade: int) -> int:
            _aulas_liberadas(consultado, quantidade)
            for pedido in PedidoFactory.create_batch(quantidade, usuario=consultado):
                PedidoHistorico.objects.create(pedido=pedido, status_novo="pago")
            with CaptureQueriesContext(connection) as consultas:
                response = client.get(self._url(consultado))
            assert response.status_code == HTTPStatus.OK
            return len(consultas)

        assert consultas_com(1) == consultas_com(4)


class TestLinkUsuariosNoMenu:
    def test_aparece_para_staff_com_permissao(self, user: Usuario, client):
        user.is_staff = True
        user.save()
        client.force_login(_com_permissao(user, "view_usuario"))

        conteudo = client.get(reverse("meu_perfil")).content.decode()

        assert reverse("equipe:usuarios") in conteudo

    def test_nao_aparece_para_staff_sem_permissao(self, user: Usuario, client):
        user.is_staff = True
        user.save()
        client.force_login(user)

        conteudo = client.get(reverse("meu_perfil")).content.decode()

        assert reverse("equipe:usuarios") not in conteudo
