from http import HTTPStatus

import pytest
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from pytest_django.asserts import assertRedirects

from gnp_lms.usuarios.models import Usuario
from gnp_lms.usuarios.tests.factories import UsuarioFactory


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
