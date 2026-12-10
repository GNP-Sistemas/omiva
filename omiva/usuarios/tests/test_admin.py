from http import HTTPStatus

import pytest
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from pytest_django.asserts import assertRedirects

from omiva.usuarios.models import Suspensao
from omiva.usuarios.models import Usuario
from omiva.usuarios.tests.factories import UsuarioFactory


class TestUsuarioAdmin:
    def test_changelist(self, admin_client):
        url = reverse("admin:usuarios_usuario_changelist")
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_search(self, admin_client):
        url = reverse("admin:usuarios_usuario_changelist")
        response = admin_client.get(url, data={"q": "test"})
        assert response.status_code == HTTPStatus.OK

    def test_add(self, admin_client):
        url = reverse("admin:usuarios_usuario_add")
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK

        response = admin_client.post(
            url,
            data={
                "email": "new-admin@example.com",
                "password1": "My_R@ndom-P@ssw0rd",
                "password2": "My_R@ndom-P@ssw0rd",
            },
        )
        assert response.status_code == HTTPStatus.FOUND
        assert Usuario.objects.filter(email="new-admin@example.com").exists()

    def test_view_usuario(self, admin_client):
        usuario = Usuario.objects.get(email="admin@example.com")
        url = reverse("admin:usuarios_usuario_change", kwargs={"object_id": usuario.pk})
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK

    @pytest.mark.django_db
    def test_allauth_login(self, rf, settings):
        request = rf.get("/fake-url")
        request.user = AnonymousUser()
        response = admin.site.login(request)

        # The `admin` login view should redirect to the `allauth` login view
        target_url = reverse(settings.LOGIN_URL) + "?next=" + request.path
        assertRedirects(response, target_url, fetch_redirect_response=False)

    @pytest.mark.django_db
    def test_login_do_admin_nao_aceita_senha_direto(self, client, settings):
        """Sem passar pelo allauth, o POST no login do admin pularia o 2FA e o
        rate limit de tentativas (#199)."""
        usuario = UsuarioFactory.create(is_staff=True, password="Senha-123-forte")

        response = client.post(
            reverse("admin:login"),
            {"username": usuario.email, "password": "Senha-123-forte"},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response["Location"].startswith(reverse(settings.LOGIN_URL))
        assert "_auth_user_id" not in client.session

    @pytest.mark.django_db
    def test_logado_sem_is_staff_recebe_403(self, client):
        client.force_login(UsuarioFactory.create())

        response = client.get(reverse("admin:login"))

        assert response.status_code == HTTPStatus.FORBIDDEN

    @pytest.mark.django_db
    def test_is_active_e_so_leitura(self, admin_client):
        """Suspender só pelo painel da equipe, com motivo, registro e e-mail
        (#11): o admin não desativa a conta."""
        usuario = UsuarioFactory.create()
        url = reverse("admin:usuarios_usuario_change", kwargs={"object_id": usuario.pk})

        response = admin_client.get(url)

        assert "is_active" not in response.context["adminform"].form.fields

    @pytest.mark.parametrize(
        ("nome", "valido"), [("", True), ("Ana Souza", True), ("Ana", False)]
    )
    def test_nome_completo_opcional_mas_validado(self, admin_client, nome, valido):
        """#30: no admin o nome é opcional, mas, se preenchido, precisa de
        nome e sobrenome."""
        usuario = UsuarioFactory.create(nome_completo="")
        url = reverse("admin:usuarios_usuario_change", kwargs={"object_id": usuario.pk})

        response = admin_client.post(
            url,
            {
                "email": usuario.email,
                "nome_completo": nome,
                "date_joined_0": "2026-12-01",
                "date_joined_1": "10:00:00",
            },
        )

        usuario.refresh_from_db()
        if valido:
            assert response.status_code == HTTPStatus.FOUND
            assert usuario.nome_completo == nome
        else:
            assert "nome_completo" in response.context["adminform"].form.errors


@pytest.mark.django_db
class TestSuspensaoAdmin:
    def test_so_leitura(self, admin_client):
        registro = Suspensao.objects.create(
            alvo=Suspensao.Alvo.USUARIO,
            acao=Suspensao.Acao.SUSPENSAO,
            usuario=UsuarioFactory.create(),
            motivo="Fraude",
        )

        lista = admin_client.get(reverse("admin:usuarios_suspensao_changelist"))
        adicionar = admin_client.get(reverse("admin:usuarios_suspensao_add"))
        apagar = admin_client.get(
            reverse("admin:usuarios_suspensao_delete", args=[registro.pk])
        )

        assert lista.status_code == HTTPStatus.OK
        assert adicionar.status_code == HTTPStatus.FORBIDDEN
        assert apagar.status_code == HTTPStatus.FORBIDDEN
