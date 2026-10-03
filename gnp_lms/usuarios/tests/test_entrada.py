"""Telas de entrada (login e verificação em duas etapas) no layout próprio."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.totp.internal.auth import TOTP
from allauth.mfa.totp.internal.auth import format_hotp_value
from allauth.mfa.totp.internal.auth import generate_totp_secret
from allauth.mfa.totp.internal.auth import hotp_value
from allauth.mfa.totp.internal.auth import yield_hotp_counters_from_time
from django.urls import reverse

from gnp_lms.core.models import ConfiguracaoSistema

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario

pytestmark = pytest.mark.django_db

SENHA = "senha-de-teste-123"
LOGIN_URL = reverse("account_login")
MFA_URL = reverse("mfa_authenticate")


@pytest.fixture
def aluno(user: Usuario) -> Usuario:
    user.set_password(SENHA)
    user.save()
    EmailAddress.objects.create(
        user=user, email=user.email, verified=True, primary=True
    )
    return user


def _codigo_atual(secret: str) -> str:
    counter = next(yield_hotp_counters_from_time())
    return format_hotp_value(hotp_value(secret, counter))


class TestLogin:
    def test_renderiza_layout_proprio_com_nome_do_sistema(self, client):
        configuracao = ConfiguracaoSistema.carregar()
        configuracao.nome_sistema = "Escola Nova"
        configuracao.save()

        response = client.get(LOGIN_URL)

        conteudo = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert "Escola Nova" in conteudo
        assert 'name="login"' in conteudo
        assert 'name="password"' in conteudo
        assert reverse("account_reset_password") in conteudo
        assert reverse("account_signup") in conteudo
        assert "carrinhoModal" not in conteudo

    def test_senha_errada_mostra_erro_e_nao_devolve_a_senha(self, client, aluno):
        response = client.post(
            LOGIN_URL, {"login": aluno.email, "password": "senha-errada"}
        )

        conteudo = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert 'class="alert alert-danger"' in conteudo
        assert f'value="{aluno.email}"' in conteudo
        assert "senha-errada" not in conteudo

    def test_sem_mfa_entra_direto(self, client, aluno):
        response = client.post(LOGIN_URL, {"login": aluno.email, "password": SENHA})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("usuarios:redirect")


class TestVerificacaoEmDuasEtapas:
    @pytest.fixture
    def secret(self, aluno: Usuario) -> str:
        secret = generate_totp_secret()
        TOTP.activate(aluno, secret)
        return secret

    def _entrar_com_senha(self, client, aluno):
        response = client.post(LOGIN_URL, {"login": aluno.email, "password": SENHA})
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == MFA_URL

    def test_pede_o_codigo_no_mesmo_layout_do_login(self, client, aluno, secret):
        self._entrar_com_senha(client, aluno)

        response = client.get(MFA_URL)

        conteudo = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert "Verificação em duas etapas" in conteudo
        assert 'name="code"' in conteudo
        assert 'autocomplete="one-time-code"' in conteudo
        assert "entrada-marca" in conteudo
        assert reverse("account_logout") in conteudo

    def test_codigo_errado_mostra_erro_e_nao_autentica(self, client, aluno, secret):
        self._entrar_com_senha(client, aluno)

        response = client.post(MFA_URL, {"code": "000000"})

        assert response.status_code == HTTPStatus.OK
        assert "is-invalid" in response.content.decode()
        assert "_auth_user_id" not in client.session

    def test_codigo_certo_conclui_o_login(self, client, aluno, secret):
        self._entrar_com_senha(client, aluno)

        response = client.post(MFA_URL, {"code": _codigo_atual(secret)})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("usuarios:redirect")
        assert client.session["_auth_user_id"] == str(aluno.pk)
