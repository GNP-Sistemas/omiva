from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.contrib import messages
from django.contrib.messages import get_messages
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.models import Permission
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import connection
from django.http import HttpRequest
from django.http import HttpResponseRedirect
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.usuarios.forms import UsuarioAdminChangeForm
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.usuarios.views import UsuarioRedirectView
from omiva.usuarios.views import UsuarioUpdateView
from omiva.usuarios.views import usuario_perfil_view
from omiva.vendas.models import PedidoHistorico
from omiva.vendas.tests.factories import PedidoFactory

if TYPE_CHECKING:
    from django.test import RequestFactory

    from omiva.usuarios.models import Usuario

pytestmark = pytest.mark.django_db


def _aulas_liberadas(usuario, quantidade=1):
    """Aulas de cursos que o usuário possui."""
    aulas = AulaFactory.create_batch(quantidade)
    for aula in aulas:
        ProdutoUsuarioFactory(usuario=usuario, produto=aula.modulo.produto)
    return aulas


class TestUsuarioUpdateView:
    """
    TODO:
        extracting view initialization code as class-scoped fixture
        would be great if only pytest-django supported non-function-scoped
        fixture db access -- this is a work-in-progress for now:
        https://github.com/pytest-dev/pytest-django/pull/258
    """

    def dummy_get_response(self, request: HttpRequest):
        return None

    def test_get_success_url(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request
        assert view.get_success_url() == "/meu-perfil/editar/"

    def test_get_object(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request

        assert view.get_object() == user

    def test_form_valid(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")

        # Add the session/message middleware to the request
        SessionMiddleware(self.dummy_get_response).process_request(request)
        MessageMiddleware(self.dummy_get_response).process_request(request)
        request.user = user

        view.request = request

        # Initialize the form
        form = UsuarioAdminChangeForm()
        form.cleaned_data = {}
        form.instance = user
        view.form_valid(form)

        messages_sent = [m.message for m in messages.get_messages(request)]
        assert messages_sent == [_("Perfil atualizado com sucesso.")]

    def test_post_valido_mostra_toast_de_sucesso(self, user: Usuario, client):
        client.force_login(user)
        response = client.post(reverse("meu_perfil_editar"), {"nome": "Novo Nome"})

        assert response.status_code == HTTPStatus.FOUND
        msgs = [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]
        assert msgs == [("success", "Perfil atualizado com sucesso.")]

    def test_post_invalido_mostra_toast_de_erro(self, user: Usuario, client):
        client.force_login(user)
        response = client.post(reverse("meu_perfil_editar"), {"nome": "x" * 256})

        assert response.status_code == HTTPStatus.OK
        msgs = [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]
        assert msgs == [("danger", "Corrija os erros indicados no formulário.")]


class TestUsuarioRedirectView:
    def test_get_redirect_url(self, user: Usuario, rf: RequestFactory):
        view = UsuarioRedirectView()
        request = rf.get("/fake-url")
        request.user = user

        view.request = request
        assert view.get_redirect_url() == "/meu-perfil/"


class TestUsuarioPerfilView:
    def test_mostra_o_usuario_logado(self, user: Usuario, client):
        client.force_login(user)
        response = client.get(reverse("meu_perfil"))

        assert response.status_code == HTTPStatus.OK
        assert response.context["usuario"] == user
        conteudo = response.content.decode()
        assert user.iniciais in conteudo
        for url in (
            reverse("meu_perfil_editar"),
            reverse("account_email"),
            reverse("mfa_index"),
            reverse("conteudos:meus_conteudos"),
            reverse("vendas:pedido_usuario_listar"),
        ):
            assert f'href="{url}"' in conteudo

    def test_perfil_por_id_exige_permissao(self, user: Usuario, client):
        outro = UsuarioFactory.create()
        client.force_login(user)

        assert client.get(f"/usuarios/{outro.pk}/").status_code == HTTPStatus.FORBIDDEN

    def test_not_authenticated(self, rf: RequestFactory):
        request = rf.get("/fake-url/")
        request.user = AnonymousUser()
        response = usuario_perfil_view(request)
        login_url = reverse(settings.LOGIN_URL)

        assert isinstance(response, HttpResponseRedirect)
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{login_url}?next=/fake-url/"

    def test_redirect_apos_login_leva_ao_perfil(self, user: Usuario, client):
        client.force_login(user)
        response = client.get(reverse("usuarios:redirect"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "/meu-perfil/"

    def test_usuario_sem_nada_renderiza_estados_vazios(self, user: Usuario, client):
        client.force_login(user)
        response = client.get(reverse("meu_perfil"))

        conteudo = response.content.decode()
        assert "Você não tem aulas em andamento." in conteudo
        assert "Nenhum pedido ainda." in conteudo

    def test_numero_de_consultas_nao_cresce_com_aulas_e_pedidos(
        self, user: Usuario, client
    ):
        client.force_login(user)
        # Aquece os caches da primeira requisição (sessão, ContentType etc.).
        client.get(reverse("meu_perfil"))

        def consultas_com(quantidade: int) -> int:
            _aulas_liberadas(user, quantidade)
            for pedido in PedidoFactory.create_batch(quantidade, usuario=user):
                PedidoHistorico.objects.create(pedido=pedido, status_novo="pago")
            with CaptureQueriesContext(connection) as consultas:
                response = client.get(reverse("meu_perfil"))
            assert response.status_code == HTTPStatus.OK
            return len(consultas)

        assert consultas_com(1) == consultas_com(4)


def _com_permissao(usuario: Usuario, *codenames: str) -> Usuario:
    usuario.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return usuario


class TestUsuarioListarAdminView:
    url = reverse("usuarios:usuario_listar_admin")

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
        assert reverse("usuarios:usuario_detalhar_admin", args=[novo.pk]) in conteudo

    @pytest.mark.parametrize("busca", ["fulano", "FULANO@exemplo"])
    def test_busca_por_nome_ou_email(self, user: Usuario, client, busca: str):
        client.force_login(_com_permissao(user, "view_usuario"))
        por_nome = UsuarioFactory.create(nome="Fulano de Tal", email="a@b.com")
        por_email = UsuarioFactory.create(nome="Beltrano", email="fulano@exemplo.com")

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
        UsuarioFactory.create_batch(26, nome="Aluno")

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


class TestUsuarioDetalharAdminView:
    def _url(self, usuario: Usuario) -> str:
        return reverse("usuarios:usuario_detalhar_admin", args=[usuario.pk])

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

        response = client.get(reverse("usuarios:usuario_detalhar_admin", args=[0]))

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
        assert reverse("usuarios:usuario_listar_admin") in conteudo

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

        assert reverse("usuarios:usuario_listar_admin") in conteudo

    def test_nao_aparece_para_staff_sem_permissao(self, user: Usuario, client):
        user.is_staff = True
        user.save()
        client.force_login(user)

        conteudo = client.get(reverse("meu_perfil")).content.decode()

        assert reverse("usuarios:usuario_listar_admin") not in conteudo
