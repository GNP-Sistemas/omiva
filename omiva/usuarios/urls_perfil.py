"""Subrotas de /meu-perfil/.

E-mail, senha e MFA reaproveitam as views do allauth com os mesmos nomes de
rota dele. Como `config/urls.py` inclui este módulo depois de
`include("allauth.urls")`, `reverse()` devolve estas URLs (o Django usa o
último padrão com o nome), e os redirects e links internos do allauth caem
no perfil sem sobrescrever nenhuma view.
"""

from allauth.account import views as account_views
from allauth.mfa.base import views as mfa_views
from allauth.mfa.recovery_codes import views as recovery_codes_views
from allauth.mfa.totp import views as totp_views
from django.urls import path
from django.views.generic import RedirectView

from omiva.usuarios.views import quero_vender_view
from omiva.usuarios.views import senha_view
from omiva.usuarios.views import usuario_perfil_view
from omiva.usuarios.views import usuario_update_view

urlpatterns = [
    path("", usuario_perfil_view, name="meu_perfil"),
    path("editar/", usuario_update_view, name="meu_perfil_editar"),
    path("vender/", quero_vender_view, name="meu_perfil_vender"),
    # Os dados de recebimento foram para a Área do afiliado (#31).
    path(
        "recebimento/",
        RedirectView.as_view(pattern_name="afiliados:recebimento", query_string=True),
    ),
    path("email/", account_views.email, name="account_email"),
    path("senha/", senha_view, name="account_change_password"),
    path("senha/", senha_view, name="account_set_password"),
    path("2fa/", mfa_views.index, name="mfa_index"),
    path("2fa/ativar/", totp_views.activate_totp, name="mfa_activate_totp"),
    path("2fa/desativar/", totp_views.deactivate_totp, name="mfa_deactivate_totp"),
    path(
        "2fa/codigos/",
        recovery_codes_views.view_recovery_codes,
        name="mfa_view_recovery_codes",
    ),
    path(
        "2fa/codigos/gerar/",
        recovery_codes_views.generate_recovery_codes,
        name="mfa_generate_recovery_codes",
    ),
    path(
        "2fa/codigos/baixar/",
        recovery_codes_views.download_recovery_codes,
        name="mfa_download_recovery_codes",
    ),
]

# Telas que saíram de /contas/ (allauth) para o perfil. Declaradas antes de
# `include("allauth.urls")` para terem prioridade; links salvos e e-mails já
# enviados continuam funcionando.
ROTAS_ANTIGAS_CONTAS = {
    "email/": "account_email",
    "password/change/": "account_change_password",
    "password/set/": "account_set_password",
    "2fa/": "mfa_index",
    "2fa/totp/activate/": "mfa_activate_totp",
    "2fa/totp/deactivate/": "mfa_deactivate_totp",
    "2fa/recovery-codes/": "mfa_view_recovery_codes",
    "2fa/recovery-codes/generate/": "mfa_generate_recovery_codes",
    "2fa/recovery-codes/download/": "mfa_download_recovery_codes",
}
