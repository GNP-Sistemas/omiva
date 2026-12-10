from __future__ import annotations

import typing

from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.conf import settings

from omiva.core.models import ConfiguracaoSistema

if typing.TYPE_CHECKING:
    from allauth.socialaccount.models import SocialLogin
    from django.http import HttpRequest

    from omiva.usuarios.models import Usuario


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return getattr(settings, "ACCOUNT_ALLOW_REGISTRATION", True)

    def send_mail(
        self,
        template_prefix: str,
        email: str,
        context: dict[str, typing.Any],
    ) -> None:
        """Os templates de e-mail usam nome, cor e contato do sistema. O
        context processor `sistema` só roda quando há request, então a
        configuração entra explicitamente no contexto."""
        context = {"sistema": ConfiguracaoSistema.carregar(), **context}
        super().send_mail(template_prefix, email, context)


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    def is_open_for_signup(
        self,
        request: HttpRequest,
        sociallogin: SocialLogin,
    ) -> bool:
        return getattr(settings, "ACCOUNT_ALLOW_REGISTRATION", True)

    def populate_user(
        self,
        request: HttpRequest,
        sociallogin: SocialLogin,
        data: dict[str, typing.Any],
    ) -> Usuario:
        """
        Populates user information from social provider info.

        See: https://docs.allauth.org/en/latest/socialaccount/advanced.html#creating-and-populating-user-instances
        """
        user = super().populate_user(request, sociallogin, data)
        if not user.nome_completo:
            if name := data.get("name"):
                user.nome_completo = name
            elif first_name := data.get("first_name"):
                user.nome_completo = first_name
                if last_name := data.get("last_name"):
                    user.nome_completo += f" {last_name}"
        return user
