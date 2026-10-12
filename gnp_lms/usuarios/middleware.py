from allauth.mfa.models import Authenticator
from allauth.mfa.utils import is_mfa_enabled
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import Resolver404
from django.urls import resolve

# O que a equipe ainda consegue abrir sem 2FA: as telas para configurá-lo
# (ativar TOTP pede reautenticação), o logout e o relatório de CSP, que o
# navegador envia sozinho.
ROTAS_LIBERADAS_SEM_MFA = frozenset(
    {
        "mfa_index",
        "mfa_activate_totp",
        "mfa_reauthenticate",
        "account_reauthenticate",
        "account_logout",
        "csp_relatorio",
    }
)


def precisa_configurar_mfa(usuario) -> bool:
    """Staff e superuser são obrigados a ter TOTP. Só códigos de recuperação
    não contam, como em usuarios/perfil.py."""
    return (
        usuario.is_authenticated
        and (usuario.is_staff or usuario.is_superuser)
        and not is_mfa_enabled(usuario, types=[Authenticator.Type.TOTP])
    )


class StaffMfaObrigatorioMiddleware:
    """Manda a equipe sem 2FA para a tela de ativação antes de qualquer outra
    página, admin e painéis internos inclusive (#199).

    Fica no site inteiro, e não só nas áreas restritas, para nenhuma view nova
    escapar da regra. Desligável por STAFF_MFA_OBRIGATORIO (desligado em
    desenvolvimento local).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            settings.STAFF_MFA_OBRIGATORIO
            and precisa_configurar_mfa(request.user)
            and not self._rota_liberada(request)
        ):
            messages.warning(
                request,
                "Ative a autenticação em dois fatores para continuar. Ela é "
                "obrigatória para contas da equipe.",
            )
            return redirect("mfa_index")
        return self.get_response(request)

    @staticmethod
    def _rota_liberada(request) -> bool:
        try:
            return resolve(request.path_info).url_name in ROTAS_LIBERADAS_SEM_MFA
        except Resolver404:
            return False
