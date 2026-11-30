from django.http import Http404


class PedidoDoUsuarioMixin:
    """Restringe o queryset de Pedido ao usuário autenticado, exceto para
    superusers e staff com a permissão vendas.view_pedido (suporte)."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        usuario = self.request.user
        if usuario.is_superuser or usuario.has_perm("vendas.view_pedido"):
            return queryset
        return queryset.filter(usuario=usuario)
