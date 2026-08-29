from django.http import Http404

from gnp_lms.vendas.models import Carrinho


class CarrinhoMixin:
    """Resolve o carrinho da requisição atual, guardado na sessão.

    Funciona tanto para usuários anônimos quanto autenticados: o carrinho é
    identificado pela sessão, e é "reivindicado" (usuario preenchido) assim
    que a requisição chega autenticada.
    """

    def get_carrinho(self):
        request = self.request
        carrinho_id = request.session.get("carrinho_id")
        carrinho = Carrinho.objects.filter(pk=carrinho_id).first() if carrinho_id else None

        if carrinho is None:
            carrinho = Carrinho.objects.create(
                usuario=request.user if request.user.is_authenticated else None,
            )
            request.session["carrinho_id"] = carrinho.pk
        elif request.user.is_authenticated and carrinho.usuario_id is None:
            carrinho.usuario = request.user
            carrinho.save(update_fields=["usuario"])

        return carrinho


class PedidoDoUsuarioMixin:
    """Restringe o queryset de Pedido ao usuário autenticado (exceto superuser)."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.user.is_superuser:
            return queryset
        return queryset.filter(usuario=self.request.user)
