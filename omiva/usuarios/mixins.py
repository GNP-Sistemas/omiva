from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect

from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.models import Produtor


class ProdutorRequeridoMixin(LoginRequiredMixin):
    """Views da área do produtor (/produtor/). Anônimo vai para o login;
    quem ainda não é produtor vai para "Quero vender", com um aviso.

    Deixa o papel em `self.produtor`: cada view filtra o que mostra por ele,
    e o que é de outro produtor dá 404.
    """

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.produtor = Produtor.objects.filter(usuario=request.user).first()
        if self.produtor is None:
            messages.info(
                request, "Cadastre-se como produtor para vender seus conteúdos."
            )
            return redirect("meu_perfil_vender")
        return super().dispatch(request, *args, **kwargs)


class RecebedorRequeridoMixin(LoginRequiredMixin):
    """Views de quem recebe no gateway, produtor ou afiliado (#10), como os
    recebimentos. Anônimo vai para o login; quem não é produtor nem tem os
    dados cadastrais vai para "Dados de recebimento", com um aviso."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        recebedor = (
            DadosCadastrais.objects.filter(usuario=request.user).exists()
            or Produtor.objects.filter(usuario=request.user).exists()
        )
        if not recebedor:
            messages.info(
                request,
                "Informe seus dados de recebimento para receber pelas vendas.",
            )
            return redirect("meu_perfil_recebimento")
        return super().dispatch(request, *args, **kwargs)
