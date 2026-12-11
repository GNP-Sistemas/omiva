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
    # Para quem o item aparece: "todos", "nao_produtor" ou "recebedor"
    # (produtor ou com os dados de recebimento, `Usuario.eh_recebedor`).
    para: str = "todos"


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
    # O produtor edita os dados na área dele, e o afiliado na Área do
    # afiliado (#31).
    ItemMenu("meu_perfil_vender", "bi-shop", _("Quero vender"), para="nao_produtor"),
    ItemMenu(
        "recebimentos:recebimentos",
        "bi-wallet2",
        _("Recebimentos"),
        frozenset(
            {
                "recebimentos:recebimentos",
                "recebimentos:extrato",
                "recebimentos:agenda",
                "recebimentos:contestar",
            }
        ),
        para="recebedor",
    ),
)


@register.inclusion_tag("usuarios/partials/_menu_lateral.html", takes_context=True)
def menu_perfil(context):
    """Menu lateral do perfil, com o item da rota atual destacado."""
    usuario = context["request"].user
    visivel = {
        "todos": True,
        "nao_produtor": not usuario.eh_produtor,
        "recebedor": usuario.eh_recebedor,
    }
    return {
        "rotulo_menu": _("Opções da conta"),
        "itens": itens_do_menu(
            context, [item for item in MENU_PERFIL if visivel[item.para]]
        ),
    }


def itens_do_menu(context, itens):
    """Os itens de um menu lateral, com o da rota atual destacado."""
    match = context["request"].resolver_match
    atual = match.view_name if match else None
    return [
        {
            "url": reverse(item.rota),
            "icone": item.icone,
            "rotulo": item.rotulo,
            "ativo": atual in (item.destaca_em or {item.rota}),
        }
        for item in itens
    ]
