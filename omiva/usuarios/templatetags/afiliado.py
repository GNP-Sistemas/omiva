from django import template
from django.utils.translation import gettext_lazy as _

from omiva.usuarios.templatetags.perfil import ItemMenu
from omiva.usuarios.templatetags.perfil import itens_do_menu

register = template.Library()

DADOS_DE_RECEBIMENTO = ItemMenu(
    "afiliados:recebimento", "bi-person-vcard", _("Dados de recebimento")
)
# O produtor tem um cadastro só: os dados dele ficam na área do produtor.
DADOS_DO_PRODUTOR = ItemMenu(
    "produtor_dados:dados", "bi-person-vcard", _("Dados de recebimento")
)

MENU_AFILIADO = (
    ItemMenu("afiliados:painel", "bi-graph-up", _("Painel")),
    ItemMenu("afiliados:vitrine", "bi-megaphone", _("Vitrine")),
    ItemMenu("afiliados:minhas", "bi-link-45deg", _("Minhas afiliações")),
    DADOS_DE_RECEBIMENTO,
    ItemMenu(
        "recebimentos:recebimentos",
        "bi-wallet2",
        _("Recebimentos"),
        para="recebedor",
    ),
)


@register.inclusion_tag("usuarios/partials/_menu_lateral.html", takes_context=True)
def menu_afiliado(context):
    """Menu lateral da Área do afiliado (#31), com o item da rota atual
    destacado. "Recebimentos" só aparece para quem já recebe."""
    usuario = context["request"].user
    recebedor = usuario.eh_recebedor
    produtor = usuario.eh_produtor
    itens = []
    for item in MENU_AFILIADO:
        if item.para == "recebedor" and not recebedor:
            continue
        if item is DADOS_DE_RECEBIMENTO and produtor:
            item = DADOS_DO_PRODUTOR  # noqa: PLW2901
        itens.append(item)
    return {
        "rotulo_menu": _("Área do afiliado"),
        "itens": itens_do_menu(context, itens),
    }
