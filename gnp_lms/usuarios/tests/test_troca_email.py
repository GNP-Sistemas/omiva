"""Conta com um e-mail só: a troca exige reautenticação, só é concluída na
verificação do novo endereço e avisa o endereço antigo (#200)."""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core import context
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from gnp_lms.core.models import ConfiguracaoSistema

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario

pytestmark = pytest.mark.django_db

SENHA = "senha-de-teste-123"
NOVO_EMAIL = "novo@exemplo.com"


@pytest.fixture(autouse=True)
def _limpar_cache():
    """O rate limit do allauth (uma confirmação por e-mail a cada 3 min) fica
    no cache: sem limpar, um teste anterior impede o envio neste."""
    cache.clear()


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
    """Login pelo formulário: o allauth registra a autenticação e a troca não
    pede reautenticação nos minutos seguintes."""
    client.post(reverse("account_login"), {"login": aluno.email, "password": SENHA})
    return client


def _pedir_troca(client):
    return client.post(
        reverse("account_email"), {"email": NOVO_EMAIL, "action_add": ""}
    )


def _link_de_confirmacao(mailoutbox) -> str:
    (mensagem,) = [m for m in mailoutbox if m.to == [NOVO_EMAIL]]
    return re.search(r"http://testserver(/\S+/)", mensagem.body).group(1)


class TestReautenticacao:
    def test_troca_sem_autenticacao_recente_pede_senha(self, client, aluno):
        client.force_login(aluno)

        response = _pedir_troca(client)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_reauthenticate"))
        assert not EmailAddress.objects.filter(email=NOVO_EMAIL).exists()

    def test_troca_depois_de_reautenticar(self, client, aluno):
        client.force_login(aluno)
        client.post(reverse("account_reauthenticate"), {"password": SENHA})

        response = _pedir_troca(client)

        assert response.url == reverse("account_email")
        assert EmailAddress.objects.filter(
            user=aluno, email=NOVO_EMAIL, verified=False
        ).exists()


class TestTrocaDeEmail:
    def test_email_atual_continua_ate_a_verificacao(self, logado, aluno):
        _pedir_troca(logado)

        aluno.refresh_from_db()
        assert aluno.email != NOVO_EMAIL
        assert EmailAddress.objects.get(user=aluno, primary=True).email == (aluno.email)

    def test_verificacao_substitui_o_email_e_avisa_o_antigo(
        self, logado, aluno, mailoutbox
    ):
        antigo = aluno.email
        _pedir_troca(logado)

        logado.post(_link_de_confirmacao(mailoutbox))

        aluno.refresh_from_db()
        assert aluno.email == NOVO_EMAIL
        assert list(
            EmailAddress.objects.filter(user=aluno).values_list("email", flat=True)
        ) == [NOVO_EMAIL]
        (aviso,) = [m for m in mailoutbox if m.to == [antigo]]
        assert "Seu e-mail foi alterado" in aviso.subject
        assert NOVO_EMAIL in aviso.body
        assert ConfiguracaoSistema.carregar().email_contato in aviso.body

    def test_novo_pedido_substitui_o_pendente(self, logado, aluno):
        _pedir_troca(logado)
        logado.post(
            reverse("account_email"),
            {"email": "outro@exemplo.com", "action_add": ""},
        )

        emails = set(
            EmailAddress.objects.filter(user=aluno).values_list("email", flat=True)
        )
        assert emails == {aluno.email, "outro@exemplo.com"}

    def test_tela_de_troca_sem_estilo_inline(self, logado):
        _pedir_troca(logado)

        conteudo = logado.get(reverse("account_email")).content.decode()

        assert "Trocando para" in conteudo
        assert "style=" not in conteudo

    def test_troca_de_senha_avisa_por_email(self, logado, aluno, mailoutbox):
        nova = "outra-senha-forte-456"
        logado.post(
            reverse("account_change_password"),
            {"oldpassword": SENHA, "password1": nova, "password2": nova},
        )

        (aviso,) = mailoutbox
        assert aviso.to == [aluno.email]
        assert "Sua senha foi alterada" in aviso.subject


AVISOS = [
    "account/email/email_changed",
    "account/email/email_deleted",
    "account/email/password_changed",
    "account/email/password_set",
    "account/email/password_reset",
    "mfa/email/totp_activated",
    "mfa/email/totp_deactivated",
    "mfa/email/recovery_codes_generated",
]
COM_LINK = {
    "account/email/email_confirmation": "activate_url",
    "account/email/email_confirmation_signup": "activate_url",
    "account/email/password_reset_key": "password_reset_url",
    "account/email/account_already_exists": "password_reset_url",
    "account/email/unknown_account": "signup_url",
}


class TestTemplatesDeEmail:
    """Todo e-mail que o allauth envia sai em HTML e texto, com a marca do
    sistema."""

    def _render(self, rf, prefixo, contexto):
        adapter = get_adapter()
        contexto = {
            "sistema": ConfiguracaoSistema.carregar(),
            "email": "aluno@exemplo.com",
            **contexto,
        }
        request = rf.get("/")
        request.session = SessionStore()
        with context.request_context(request):
            return adapter.render_mail(prefixo, "aluno@exemplo.com", contexto)

    @pytest.mark.parametrize("prefixo", AVISOS)
    def test_aviso(self, rf, prefixo):
        sistema = ConfiguracaoSistema.carregar()
        mensagem = self._render(
            rf,
            prefixo,
            {
                "timestamp": timezone.now(),
                "ip": "203.0.113.7",
                "user_agent": "<script>navegador</script>",
                "from_email": "antigo@exemplo.com",
                "to_email": "novo@exemplo.com",
                "deleted_email": "removido@exemplo.com",
            },
        )
        (html, tipo) = mensagem.alternatives[0]

        assert tipo == "text/html"
        assert sistema.nome_sistema in mensagem.body
        assert sistema.nome_sistema in html
        assert sistema.cor_primaria in html
        assert "203.0.113.7" in mensagem.body
        assert "203.0.113.7" in html
        assert sistema.email_contato in html
        assert "<script>" not in html
        assert "Hello" not in mensagem.body

    @pytest.mark.parametrize(("prefixo", "variavel"), COM_LINK.items())
    def test_email_com_link(self, rf, prefixo, variavel):
        url = "https://exemplo.com/acao/?a=1&b=2"
        mensagem = self._render(rf, prefixo, {variavel: url})
        (html, _) = mensagem.alternatives[0]

        assert url in mensagem.body
        assert 'href="https://exemplo.com/acao/?a=1&amp;b=2"' in html
        assert ConfiguracaoSistema.carregar().nome_sistema in html
        assert "Hello" not in mensagem.body
