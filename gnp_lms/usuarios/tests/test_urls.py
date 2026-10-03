from __future__ import annotations

import pytest
from django.urls import resolve
from django.urls import reverse


def test_meu_perfil():
    assert reverse("meu_perfil") == "/meu-perfil/"
    assert resolve("/meu-perfil/").view_name == "meu_perfil"


def test_usuario_listar_admin():
    assert reverse("usuarios:usuario_listar_admin") == "/usuarios/listar/"
    assert resolve("/usuarios/listar/").view_name == "usuarios:usuario_listar_admin"


def test_usuario_detalhar_admin():
    assert (
        reverse("usuarios:usuario_detalhar_admin", kwargs={"pk": 1}) == "/usuarios/1/"
    )
    assert resolve("/usuarios/1/").view_name == "usuarios:usuario_detalhar_admin"


@pytest.mark.parametrize(
    ("nome", "url"),
    [
        ("meu_perfil_editar", "/meu-perfil/editar/"),
        ("account_email", "/meu-perfil/email/"),
        ("account_change_password", "/meu-perfil/senha/"),
        ("account_set_password", "/meu-perfil/senha/"),
        ("mfa_index", "/meu-perfil/2fa/"),
        ("mfa_activate_totp", "/meu-perfil/2fa/ativar/"),
        ("mfa_deactivate_totp", "/meu-perfil/2fa/desativar/"),
        ("mfa_view_recovery_codes", "/meu-perfil/2fa/codigos/"),
        ("mfa_generate_recovery_codes", "/meu-perfil/2fa/codigos/gerar/"),
        ("mfa_download_recovery_codes", "/meu-perfil/2fa/codigos/baixar/"),
    ],
)
def test_subrotas_do_perfil(nome, url):
    assert reverse(nome) == url
    assert resolve(url).url_name in {nome, "account_change_password"}


@pytest.mark.parametrize(
    "nome",
    [
        "account_login",
        "account_logout",
        "account_reauthenticate",
        "account_reset_password",
        "account_confirm_email",
        "mfa_authenticate",
        "mfa_reauthenticate",
    ],
)
def test_fluxos_de_entrada_continuam_em_contas(nome):
    kwargs = {"key": "abc"} if nome == "account_confirm_email" else {}
    assert reverse(nome, kwargs=kwargs).startswith("/contas/")


def test_redirect():
    assert reverse("usuarios:redirect") == "/usuarios/~redirect/"
    assert resolve("/usuarios/~redirect/").view_name == "usuarios:redirect"
