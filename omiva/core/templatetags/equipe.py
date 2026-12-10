from dataclasses import dataclass

from django import template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

register = template.Library()


@dataclass(frozen=True)
class ItemMenuEquipe:
    rota: str
    icone: str
    rotulo: str
    # Permissão para ver a seção; vazia = qualquer um da equipe.
    permissao: str
    # Nomes de URL (sem o namespace "equipe") em que o item fica destacado.
    rotas_ativas: frozenset[str]


MENU_EQUIPE = (
    ItemMenuEquipe(
        "equipe:painel", "bi-speedometer2", _("Painel"), "", frozenset({"painel"})
    ),
    ItemMenuEquipe(
        "equipe:usuarios",
        "bi-people",
        _("Usuários"),
        "usuarios.view_usuario",
        frozenset({"usuarios", "usuario", "usuario_suspender", "usuario_reativar"}),
    ),
    ItemMenuEquipe(
        "equipe:produtores",
        "bi-shop",
        _("Produtores"),
        "usuarios.view_produtor",
        frozenset({"produtores", "produtor_suspender", "produtor_reativar"}),
    ),
    ItemMenuEquipe(
        "equipe:produtos",
        "bi-box-seam",
        _("Produtos"),
        "conteudos.view_produto",
        frozenset({"produtos", "produto", "produto_suspender", "produto_reativar"}),
    ),
    ItemMenuEquipe(
        "equipe:divergencias",
        "bi-exclamation-diamond",
        _("Divergências de saldo"),
        "financeiro.view_divergenciasaldo",
        frozenset({"divergencias", "divergencia_conferir"}),
    ),
    ItemMenuEquipe(
        "equipe:contas_recusadas",
        "bi-person-x",
        _("Contas recusadas"),
        "financeiro.view_contarecebimento",
        frozenset({"contas_recusadas"}),
    ),
)


def itens_visiveis(usuario):
    """Itens do menu da equipe que `usuario` pode abrir."""
    return [
        item
        for item in MENU_EQUIPE
        if usuario.is_staff and (not item.permissao or usuario.has_perm(item.permissao))
    ]


@register.simple_tag(takes_context=True)
def itens_equipe(context):
    """Itens do menu "Equipe" do navbar, já filtrados pelas permissões."""
    return [
        {"url": reverse(item.rota), "icone": item.icone, "rotulo": item.rotulo}
        for item in itens_visiveis(context["request"].user)
    ]


@register.inclusion_tag("core/equipe/_menu.html", takes_context=True)
def menu_equipe(context):
    """Menu lateral do painel da equipe, com o item da seção atual
    destacado."""
    request = context["request"]
    match = request.resolver_match
    atual = match.url_name if match and match.namespace == "equipe" else None
    return {
        "itens": [
            {
                "url": reverse(item.rota),
                "icone": item.icone,
                "rotulo": item.rotulo,
                "ativo": atual in item.rotas_ativas,
            }
            for item in itens_visiveis(request.user)
        ]
    }
