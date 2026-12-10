"""Subrotas de /meu-perfil/ (editar, e-mail, senha e 2FA) com a sidebar do
perfil, reaproveitando as views do allauth."""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import SECRET_SESSION_KEY
from allauth.mfa.totp.internal.auth import format_hotp_value
from allauth.mfa.totp.internal.auth import hotp_value
from allauth.mfa.totp.internal.auth import yield_hotp_counters_from_time
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.usuarios.tests.factories import UsuarioFactory

if TYPE_CHECKING:
    from omiva.usuarios.models import Usuario

pytestmark = pytest.mark.django_db

SENHA = "senha-de-teste-123"
SUBROTAS = [
    "/meu-perfil/editar/",
    "/meu-perfil/email/",
    "/meu-perfil/senha/",
    "/meu-perfil/2fa/",
    "/meu-perfil/2fa/ativar/",
    "/meu-perfil/2fa/desativar/",
    "/meu-perfil/2fa/codigos/",
    "/meu-perfil/2fa/codigos/gerar/",
]


@pytest.fixture
def aluno(user: Usuario) -> Usuario:
    user.set_password(SENHA)
    user.save()
    EmailAddress.objects.create(
        user=user, email=user.email, verified=True, primary=True
    )
    return user


@pytest.fixture
def logado(client, aluno):
    """Login pelo formulário (não force_login), para o allauth registrar a
    autenticação e as telas de MFA não pedirem reautenticação."""
    response = client.post(
        reverse("account_login"), {"login": aluno.email, "password": SENHA}
    )
    assert response.status_code == HTTPStatus.FOUND
    return client


def item_ativo(conteudo: str) -> str:
    ativos = re.findall(
        r'class="list-group-item list-group-item-action active"\s+'
        r'href="([^"]+)"\s+aria-current="page"',
        conteudo,
    )
    assert len(ativos) == 1, ativos
    return ativos[0]


def mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


class TestAcesso:
    @pytest.mark.parametrize("url", ["/meu-perfil/", *SUBROTAS])
    def test_anonimo_vai_para_o_login(self, client, url):
        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    @pytest.mark.parametrize(
        "url",
        [
            "/meu-perfil/editar/",
            "/meu-perfil/email/",
            "/meu-perfil/senha/",
            "/meu-perfil/2fa/",
            "/meu-perfil/2fa/ativar/",
        ],
    )
    def test_renderiza_com_a_sidebar_do_perfil(self, logado, aluno, url):
        response = logado.get(url)

        conteudo = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert 'class="perfil-avatar' in conteudo
        assert aluno.email in conteudo
        assert f'href="{reverse("meu_perfil")}"' in conteudo
        assert 'class="col-lg-8 col-xl-9"' in conteudo


class TestMenu:
    def test_ordem_dos_itens(self, logado):
        conteudo = logado.get(reverse("meu_perfil")).content.decode()

        rotulos = re.findall(r"</i>([^<]+)</a>", conteudo.split("perfil-menu")[1])
        assert rotulos[:7] == [
            "Visão geral",
            "Editar perfil",
            "E-mail",
            "Senha",
            "Dois fatores (MFA)",
            "Meus conteúdos",
            "Meus pedidos",
        ]

    @pytest.mark.parametrize(
        ("url", "destacado"),
        [
            ("/meu-perfil/", "/meu-perfil/"),
            ("/meu-perfil/editar/", "/meu-perfil/editar/"),
            ("/meu-perfil/email/", "/meu-perfil/email/"),
            ("/meu-perfil/senha/", "/meu-perfil/senha/"),
            ("/meu-perfil/2fa/", "/meu-perfil/2fa/"),
            ("/meu-perfil/2fa/ativar/", "/meu-perfil/2fa/"),
        ],
    )
    def test_destaca_o_item_da_rota_atual(self, logado, url, destacado):
        conteudo = logado.get(url).content.decode()

        assert item_ativo(conteudo) == destacado

    def test_codigos_de_recuperacao_destacam_dois_fatores(self, logado):
        logado.get(reverse("mfa_activate_totp"))  # gera o segredo na sessão
        secret = logado.session[SECRET_SESSION_KEY]
        logado.post(reverse("mfa_activate_totp"), {"code": _codigo(secret)})

        conteudo = logado.get(reverse("mfa_view_recovery_codes")).content.decode()

        assert item_ativo(conteudo) == "/meu-perfil/2fa/"


class TestRedirectsDasUrlsAntigas:
    @pytest.mark.parametrize(
        ("antiga", "nova"),
        [
            ("/usuarios/~update/", "/meu-perfil/editar/"),
            ("/contas/email/", "/meu-perfil/email/"),
            ("/contas/password/change/", "/meu-perfil/senha/"),
            ("/contas/password/set/", "/meu-perfil/senha/"),
            ("/contas/2fa/", "/meu-perfil/2fa/"),
            ("/contas/2fa/totp/activate/", "/meu-perfil/2fa/ativar/"),
            ("/contas/2fa/totp/deactivate/", "/meu-perfil/2fa/desativar/"),
            ("/contas/2fa/recovery-codes/", "/meu-perfil/2fa/codigos/"),
            ("/contas/2fa/recovery-codes/generate/", "/meu-perfil/2fa/codigos/gerar/"),
            ("/contas/2fa/recovery-codes/download/", "/meu-perfil/2fa/codigos/baixar/"),
        ],
    )
    def test_redireciona_para_a_subrota(self, client, antiga, nova):
        response = client.get(antiga)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == nova

    def test_preserva_a_query_string(self, client):
        response = client.get("/contas/email/?next=/x/")

        assert response.url == "/meu-perfil/email/?next=/x/"


class TestFluxos:
    def test_editar_nome_volta_para_editar(self, logado, aluno):
        response = logado.post(
            reverse("meu_perfil_editar"), {"nome_completo": "Novo Nome"}
        )

        aluno.refresh_from_db()
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "/meu-perfil/editar/"
        assert aluno.nome_completo == "Novo Nome"

    def test_adicionar_email_volta_para_email(self, logado, aluno):
        response = logado.post(
            reverse("account_email"),
            {"email": "outro@exemplo.com", "action_add": ""},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "/meu-perfil/email/"
        assert EmailAddress.objects.filter(
            user=aluno, email="outro@exemplo.com"
        ).exists()

    def test_trocar_senha_volta_para_senha(self, logado, aluno):
        nova = "outra-senha-forte-456"
        response = logado.post(
            reverse("account_change_password"),
            {"oldpassword": SENHA, "password1": nova, "password2": nova},
        )

        aluno.refresh_from_db()
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == "/meu-perfil/senha/"
        assert aluno.check_password(nova)

    def test_sem_senha_define_uma_na_mesma_rota(self, client):
        sem_senha = UsuarioFactory.create()
        sem_senha.set_unusable_password()
        sem_senha.save()
        client.force_login(sem_senha)
        nova = "senha-nova-forte-789"

        get = client.get(reverse("account_set_password"))
        post = client.post(
            reverse("account_set_password"), {"password1": nova, "password2": nova}
        )

        sem_senha.refresh_from_db()
        assert get.status_code == HTTPStatus.OK
        assert 'name="oldpassword"' not in get.content.decode()
        assert post.status_code == HTTPStatus.FOUND
        assert post.url == "/meu-perfil/senha/"
        assert sem_senha.check_password(nova)

    def test_ativar_totp_termina_no_2fa_do_perfil(self, logado, aluno):
        logado.get(reverse("mfa_activate_totp"))
        secret = logado.session[SECRET_SESSION_KEY]

        response = logado.post(reverse("mfa_activate_totp"), {"code": _codigo(secret)})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith("/meu-perfil/2fa/")
        assert Authenticator.objects.filter(
            user=aluno, type=Authenticator.Type.TOTP
        ).exists()


def test_confirmacao_de_logout_fica_fora_do_perfil(logado):
    response = logado.get(reverse("account_logout"))

    conteudo = response.content.decode()
    assert response.status_code == HTTPStatus.OK
    assert "perfil-menu" not in conteudo
    assert f'action="{reverse("account_logout")}"' in conteudo


def _codigo(secret: str) -> str:
    counter = next(yield_hotp_counters_from_time())
    return format_hotp_value(hotp_value(secret, counter))
