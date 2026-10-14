from __future__ import annotations

import sys
import warnings

import pytest
from django.conf import Settings
from django.utils.deprecation import RemovedInDjango70Warning

PRODUCAO = "config.settings.production"

# Só as variáveis sem default em production.py; base.py já foi importado pelas
# settings de teste e não é reexecutado.
ENV_PRODUCAO = {
    "DJANGO_SECRET_KEY": "x",
    "MIDIA_PROTEGIDA_SECURE_LINK_SECRET": "x",
    "DJANGO_ADMIN_URL": "admin/",
    "DJANGO_EMAIL_HOST": "smtp.exemplo.com",
    "DJANGO_EMAIL_HOST_USER": "usuario",
    "DJANGO_EMAIL_HOST_PASSWORD": "senha",
    "DJANGO_DEFAULT_FROM_EMAIL": "noreply@exemplo.com",
    "DJANGO_DOMINIO": "cursos.exemplo.com.br",
    "STRIPE_API_KEY": "x",
    "STRIPE_PUBLIC_KEY": "x",
    "STRIPE_WEBHOOK_SECRET": "x",
    "STRIPE_IDEMPOTENCY_PREFIX": "teste",
}


def carregar(modulo, monkeypatch, **env):
    for nome, valor in (ENV_PRODUCAO | env).items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.delitem(sys.modules, modulo, raising=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RemovedInDjango70Warning)
        return Settings(modulo)


@pytest.mark.parametrize(
    "modulo",
    ["config.settings.local", "config.settings.test", PRODUCAO],
)
def test_settings_configuram_email_so_por_mailers(modulo, monkeypatch):
    configuracao = carregar(modulo, monkeypatch)

    assert "default" in configuracao.MAILERS


def test_local_envia_para_o_mailpit(monkeypatch):
    monkeypatch.delenv("EMAIL_HOST", raising=False)
    mailer = carregar("config.settings.local", monkeypatch).MAILERS["default"]

    assert mailer["BACKEND"] == "django.core.mail.backends.smtp.EmailBackend"
    assert mailer["OPTIONS"]["host"] == "mailpit"
    assert mailer["OPTIONS"]["port"] == 1025


def test_producao_le_smtp_das_variaveis_de_ambiente(monkeypatch):
    mailer = carregar(PRODUCAO, monkeypatch).MAILERS["default"]

    assert mailer["BACKEND"] == "django.core.mail.backends.smtp.EmailBackend"
    assert mailer["OPTIONS"] == {
        "host": "smtp.exemplo.com",
        "port": 587,
        "use_tls": True,
        "username": "usuario",
        "password": "senha",
        "timeout": 5,
    }


def test_producao_converte_porta_e_tls(monkeypatch):
    opcoes = carregar(
        PRODUCAO,
        monkeypatch,
        DJANGO_EMAIL_PORT="465",
        DJANGO_EMAIL_USE_TLS="False",
    ).MAILERS["default"]["OPTIONS"]

    assert opcoes["port"] == 465
    assert opcoes["use_tls"] is False


def test_producao_monta_a_url_dos_links_dos_emails_pelo_dominio(monkeypatch):
    """O DOMINIO da stack chega pelo docker-compose.production.yml (issue #245)."""
    configuracao = carregar(PRODUCAO, monkeypatch, DJANGO_DOMINIO="homolog.exemplo.com")

    assert configuracao.URL_BASE == "https://homolog.exemplo.com"
