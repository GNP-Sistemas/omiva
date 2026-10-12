from __future__ import annotations

from http import HTTPStatus

import pytest
from allauth.mfa.models import Authenticator
from django.contrib.messages import get_messages
from django.urls import reverse
from pytest_django.asserts import assertRedirects

from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _mfa_obrigatorio(settings):
    settings.STAFF_MFA_OBRIGATORIO = True


def _logar(client, **kwargs):
    usuario = UsuarioFactory.create(**kwargs)
    client.force_login(usuario)
    return usuario


class TestStaffMfaObrigatorioMiddleware:
    @pytest.mark.parametrize(
        "papel", [{"is_staff": True}, {"is_staff": True, "is_superuser": True}]
    )
    def test_equipe_sem_2fa_e_redirecionada_para_configurar(self, client, papel):
        _logar(client, **papel)

        response = client.get(reverse("admin:index"))

        assertRedirects(response, reverse("mfa_index"), fetch_redirect_response=False)

    def test_superuser_sem_is_staff_tambem_e_redirecionado(self, client):
        _logar(client, is_superuser=True)

        response = client.get(reverse("core:configuracoes"))

        assertRedirects(response, reverse("mfa_index"), fetch_redirect_response=False)

    def test_bloqueia_tambem_post_e_paginas_fora_do_admin(self, client):
        _logar(client, is_staff=True)

        assert client.get(reverse("meu_perfil")).status_code == HTTPStatus.FOUND
        assert client.post(reverse("meu_perfil_editar")).status_code == (
            HTTPStatus.FOUND
        )

    def test_redirecionamento_explica_o_motivo(self, client):
        _logar(client, is_staff=True)

        response = client.get(reverse("meu_perfil"))

        mensagens = [str(m) for m in get_messages(response.wsgi_request)]
        assert any("dois fatores" in m for m in mensagens)

    @pytest.mark.parametrize(
        "rota", ["mfa_index", "mfa_activate_totp", "account_reauthenticate"]
    )
    def test_rotas_para_configurar_o_2fa_ficam_liberadas(self, client, rota):
        _logar(client, is_staff=True)

        response = client.get(reverse(rota))

        assert response.get("Location") != reverse("mfa_index")

    def test_logout_fica_liberado(self, client):
        _logar(client, is_staff=True)

        response = client.post(reverse("account_logout"))

        assert response.get("Location") != reverse("mfa_index")
        assert "_auth_user_id" not in client.session

    def test_equipe_com_totp_acessa_normalmente(self, client):
        usuario = _logar(client, is_staff=True, is_superuser=True)
        Authenticator.objects.create(
            user=usuario, type=Authenticator.Type.TOTP, data={}
        )

        response = client.get(reverse("admin:index"))

        assert response.status_code == HTTPStatus.OK

    def test_so_codigos_de_recuperacao_nao_contam_como_2fa(self, client):
        usuario = _logar(client, is_staff=True)
        Authenticator.objects.create(
            user=usuario, type=Authenticator.Type.RECOVERY_CODES, data={}
        )

        response = client.get(reverse("meu_perfil"))

        assertRedirects(response, reverse("mfa_index"), fetch_redirect_response=False)

    def test_usuario_comum_sem_2fa_nao_e_afetado(self, client):
        _logar(client)

        response = client.get(reverse("meu_perfil"))

        assert response.status_code == HTTPStatus.OK

    def test_anonimo_nao_e_afetado(self, client):
        response = client.get(reverse("account_login"))

        assert response.status_code == HTTPStatus.OK

    def test_desligado_pela_setting(self, client, settings):
        settings.STAFF_MFA_OBRIGATORIO = False
        _logar(client, is_staff=True, is_superuser=True)

        response = client.get(reverse("admin:index"))

        assert response.status_code == HTTPStatus.OK
