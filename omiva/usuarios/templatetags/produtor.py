from dataclasses import dataclass

from django import template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

register = template.Library()


@dataclass(frozen=True)
class ItemMenuProdutor:
    rota: str
    icone: str
    rotulo: str
    # Namespaces de URL em que o item fica destacado.
    namespaces: frozenset[str]


MENU_PRODUTOR = (
    ItemMenuProdutor(
        "produtor_painel:painel",
        "bi-graph-up",
        _("Painel"),
        frozenset({"produtor_painel"}),
    ),
    ItemMenuProdutor(
        "produtor:produtos",
        "bi-box-seam",
        _("Produtos"),
        frozenset({"produtor", "produtor_afiliados"}),
    ),
    ItemMenuProdutor(
        "produtor_cupons:cupons",
        "bi-ticket-perforated",
        _("Cupons"),
        frozenset({"produtor_cupons"}),
    ),
    ItemMenuProdutor(
        "produtor_dados:dados",
        "bi-person-vcard",
        _("Dados de produtor"),
        frozenset({"produtor_dados"}),
    ),
    ItemMenuProdutor(
        "recebimentos:recebimentos",
        "bi-wallet2",
        _("Recebimentos"),
        frozenset({"recebimentos"}),
    ),
)


@register.inclusion_tag("usuarios/partials/_menu_lateral.html", takes_context=True)
def menu_produtor(context):
    """Menu lateral da área do produtor, com o item da seção atual destacado."""
    match = context["request"].resolver_match
    namespace = match.namespace if match else None
    return {
        "rotulo_menu": _("Área do produtor"),
        "itens": [
            {
                "url": reverse(item.rota),
                "icone": item.icone,
                "rotulo": item.rotulo,
                "ativo": namespace in item.namespaces,
            }
            for item in MENU_PRODUTOR
        ],
    }
