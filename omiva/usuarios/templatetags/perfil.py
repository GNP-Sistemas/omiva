from dataclasses import dataclass

from django import template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

register = template.Library()


@dataclass(frozen=True)
class ItemMenu:
    rota: str
    icone: str
    rotulo: str
    # Rotas em que o item fica destacado; vazio = só a própria `rota`.
    destaca_em: frozenset[str] = frozenset()
    # Rótulo para quem já é produtor, quando muda.
    rotulo_produtor: str | None = None


MENU_PERFIL = (
    ItemMenu("meu_perfil", "bi-grid", _("Visão geral")),
    ItemMenu("meu_perfil_editar", "bi-pencil-square", _("Editar perfil")),
    ItemMenu("account_email", "bi-envelope", _("E-mail")),
    ItemMenu(
        "account_change_password",
        "bi-key",
        _("Senha"),
        frozenset({"account_change_password", "account_set_password"}),
    ),
    ItemMenu(
        "mfa_index",
        "bi-shield-lock",
        _("Dois fatores (MFA)"),
        frozenset(
            {
                "mfa_index",
                "mfa_activate_totp",
                "mfa_deactivate_totp",
                "mfa_view_recovery_codes",
                "mfa_generate_recovery_codes",
            }
        ),
    ),
    ItemMenu("conteudos:meus_conteudos", "bi-collection-play", _("Meus conteúdos")),
    ItemMenu("vendas:pedido_usuario_listar", "bi-receipt", _("Meus pedidos")),
    ItemMenu(
        "meu_perfil_vender",
        "bi-shop",
        _("Quero vender"),
        rotulo_produtor=_("Dados de produtor"),
    ),
)


@register.inclusion_tag("usuarios/partials/_menu_perfil.html", takes_context=True)
def menu_perfil(context):
    """Menu lateral do perfil, com o item da rota atual destacado."""
    request = context["request"]
    match = request.resolver_match
    atual = match.view_name if match else None
    produtor = request.user.eh_produtor
    return {
        "itens": [
            {
                "url": reverse(item.rota),
                "icone": item.icone,
                "rotulo": (produtor and item.rotulo_produtor) or item.rotulo,
                "ativo": atual in (item.destaca_em or {item.rota}),
            }
            for item in MENU_PERFIL
        ]
    }
