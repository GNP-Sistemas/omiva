import pytest
from allauth.socialaccount.models import SocialAccount
from allauth.socialaccount.models import SocialLogin
from django.test import RequestFactory

from omiva.usuarios.adapters import SocialAccountAdapter
from omiva.usuarios.models import Usuario


def _populate(data, usuario=None):
    sociallogin = SocialLogin(
        user=usuario or Usuario(),
        account=SocialAccount(provider="google"),
    )
    return SocialAccountAdapter().populate_user(
        RequestFactory().get("/"),
        sociallogin,
        data,
    )


class TestSocialAccountAdapterPopulateUser:
    def test_usa_name_do_provedor(self):
        usuario = _populate({"name": "Ana Souza", "first_name": "Outro"})
        assert usuario.nome_completo == "Ana Souza"

    def test_junta_first_name_e_last_name(self):
        usuario = _populate({"first_name": "Ana", "last_name": "Souza"})
        assert usuario.nome_completo == "Ana Souza"

    def test_so_first_name(self):
        usuario = _populate({"first_name": "Ana"})
        assert usuario.nome_completo == "Ana"

    def test_sem_nome_fica_vazio(self):
        usuario = _populate({"email": "ana@example.com"})
        assert usuario.nome_completo == ""
        assert usuario.email == "ana@example.com"

    def test_nao_sobrescreve_nome_existente(self):
        usuario = _populate({"name": "Ana Souza"}, usuario=Usuario(nome_completo="Ana"))
        assert usuario.nome_completo == "Ana"


def test_usuario_nao_tem_campos_first_name_e_last_name():
    campos = {campo.name for campo in Usuario._meta.get_fields()}
    assert "first_name" not in campos
    assert "last_name" not in campos


@pytest.mark.django_db
def test_signup_social_grava_so_nome():
    usuario = _populate(
        {"first_name": "Ana", "last_name": "Souza", "email": "ana@example.com"}
    )
    usuario.save()
    usuario.refresh_from_db()
    assert usuario.nome_completo == "Ana Souza"
