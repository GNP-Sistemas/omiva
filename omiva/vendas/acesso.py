"""Quem pode ver e pagar um pedido (#7).

Na compra sem conta, o pedido só ganha `usuario` quando o pagamento é
aprovado. Até lá (e depois, para acompanhar), o comprador chega a ele:

- pela sessão do navegador em que fechou o checkout (`lembrar_pedido`);
- pelo link assinado do e-mail "pedido recebido" (`link_do_pedido`), que
  vale pelo prazo de pagamento e põe o pedido na sessão.

Nunca pelo e-mail digitado: quem digitasse o e-mail de outra pessoa veria
o pedido dela.
"""

from datetime import timedelta

from django.core import signing
from django.db.models import Q

from omiva.core.emails import url_absoluta
from omiva.core.models import ConfiguracaoVendas
from omiva.vendas.models import Pedido

CHAVE_SESSAO = "vendas_pedidos"
# Pedidos guardados por sessão: os mais recentes ficam.
LIMITE_SESSAO = 20
_SALT_LINK = "omiva.vendas.link_do_pedido"


def lembrar_pedido(request, pedido: Pedido) -> None:
    """Dá a este navegador acesso ao pedido."""
    ids = [pk for pk in request.session.get(CHAVE_SESSAO, []) if pk != pedido.pk]
    ids.append(pedido.pk)
    request.session[CHAVE_SESSAO] = ids[-LIMITE_SESSAO:]


def pedidos_do_comprador(request, queryset=None):
    """Pedidos que esta requisição pode pagar e acompanhar: os da conta
    logada e os guardados na sessão."""
    queryset = Pedido.objects.all() if queryset is None else queryset
    filtro = Q(pk__in=request.session.get(CHAVE_SESSAO, []))
    if request.user.is_authenticated:
        filtro |= Q(usuario=request.user)
    return queryset.filter(filtro)


def pedidos_visiveis(request, queryset=None):
    """`pedidos_do_comprador` e, para o suporte (superusuário ou permissão
    vendas.view_pedido), todos."""
    queryset = Pedido.objects.all() if queryset is None else queryset
    usuario = request.user
    if usuario.is_authenticated and (
        usuario.is_superuser or usuario.has_perm("vendas.view_pedido")
    ):
        return queryset
    return pedidos_do_comprador(request, queryset)


def link_do_pedido(pedido: Pedido) -> str:
    """Link absoluto e assinado que abre o pedido sem login."""
    token = signing.dumps(pedido.pk, salt=_SALT_LINK, compress=True)
    return url_absoluta("vendas:pedido_acessar", token=token)


def pedido_do_link(token: str) -> Pedido | None:
    """O pedido de um link de `link_do_pedido` ainda válido (dentro do prazo
    de pagamento do painel), ou None."""
    horas = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas
    try:
        pk = signing.loads(token, salt=_SALT_LINK, max_age=timedelta(hours=horas))
    except signing.BadSignature:
        return None
    return Pedido.objects.filter(pk=pk).first()
