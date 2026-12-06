import logging

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View
from django_ratelimit.decorators import ratelimit

from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos.gateways import EstornoFalhou
from omiva.pagamentos.models import Reembolso
from omiva.pagamentos.services import EstornoNaoPermitido
from omiva.pagamentos.services import ReembolsoNaoPermitido
from omiva.pagamentos.services import pagamento_aprovado
from omiva.pagamentos.services import pode_pedir_reembolso
from omiva.pagamentos.services import solicitar_reembolso
from omiva.vendas.models import Pedido

logger = logging.getLogger(__name__)


class ReembolsoForm(forms.ModelForm):
    class Meta:
        model = Reembolso
        fields = ["motivo", "comentario"]
        labels = {
            "motivo": "Motivo (opcional)",
            "comentario": "Quer contar mais? (opcional)",
        }
        widgets = {"comentario": forms.Textarea(attrs={"rows": 3})}


@method_decorator(
    ratelimit(key="user", rate="5/m", method="POST", block=True), name="post"
)
class PedidoReembolsoView(LoginRequiredMixin, View):
    """Reembolso pedido pelo comprador dentro da garantia (#9). Só a conta
    dona do pedido: o pedido de outra conta dá 404, mesmo guardado na
    sessão. Fora da garantia, a página volta para o pedido."""

    template_name = "pagamentos/pedido_reembolso.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.pedido = get_object_or_404(
                Pedido, pk=kwargs["pedido_pk"], usuario=request.user
            )
        return super().dispatch(request, *args, **kwargs)

    def _fora_do_prazo(self):
        messages.error(
            self.request,
            "Este pedido não pode mais ser reembolsado por aqui: a garantia "
            "terminou, o reembolso já foi pedido ou o pagamento não está aprovado.",
        )
        return redirect("vendas:pedido_detalhar", pk=self.pedido.pk)

    def _render(self, form):
        pagamento = pagamento_aprovado(self.pedido)
        a_devolver = para_centavos(pagamento.valor) - financeiro.estornado_centavos(
            pagamento
        )
        return render(
            self.request,
            self.template_name,
            {
                "pedido": self.pedido,
                "pagamento": pagamento,
                "valor": de_centavos(a_devolver),
                "form": form,
            },
        )

    def get(self, request, *args, **kwargs):
        if not pode_pedir_reembolso(self.pedido, request.user):
            return self._fora_do_prazo()
        return self._render(ReembolsoForm())

    def post(self, request, *args, **kwargs):
        if not pode_pedir_reembolso(self.pedido, request.user):
            return self._fora_do_prazo()
        form = ReembolsoForm(request.POST)
        if not form.is_valid():
            return self._render(form)
        try:
            solicitar_reembolso(
                self.pedido,
                request.user,
                motivo=form.cleaned_data["motivo"],
                comentario=form.cleaned_data["comentario"],
            )
        except ReembolsoNaoPermitido:
            # Outro envio (duplo clique) pediu primeiro, ou o prazo acabou agora.
            return self._fora_do_prazo()
        except EstornoFalhou, EstornoNaoPermitido:
            logger.exception(
                "Reembolso do pedido #%s não pôde ser pedido.", self.pedido.pk
            )
            messages.error(
                request,
                "Não conseguimos pedir o reembolso agora. Tente de novo em alguns "
                "minutos; se continuar, fale com o suporte.",
            )
            return redirect("vendas:pedido_detalhar", pk=self.pedido.pk)
        messages.success(
            request,
            "Reembolso solicitado. Avisaremos por e-mail quando ele for concluído.",
        )
        return redirect("vendas:pedido_detalhar", pk=self.pedido.pk)
