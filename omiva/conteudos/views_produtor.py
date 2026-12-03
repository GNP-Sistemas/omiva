"""Área do produtor (/produtor/, issue #5): produtos, módulos, aulas,
arquivos e o upload em partes.

Tudo é filtrado pelo produtor logado (ProdutorRequeridoMixin): o produto,
módulo, aula ou arquivo de outro produtor dá 404.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView
from django.views.generic import View
from django_ratelimit.decorators import ratelimit

from omiva.conteudos import envios
from omiva.conteudos.forms import ProdutoForm
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Envio
from omiva.conteudos.models import Produto
from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.core.mixins import MensagemSucessoMixin
from omiva.usuarios.mixins import ProdutorRequeridoMixin


def _url_produto(produto):
    return reverse("produtor:produto", kwargs={"pk": produto.pk})


# Produtos


class ProdutoListarView(ProdutorRequeridoMixin, ListView):
    template_name = "conteudos/produtor/produto_listar.html"
    context_object_name = "produtos"

    def get_queryset(self):
        return self.produtor.produtos.order_by("-data_atualizacao", "-pk")


class ProdutoCriarView(
    ProdutorRequeridoMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, CreateView
):
    """Cria o produto como rascunho; o produtor publica depois de cadastrar
    o conteúdo."""

    model = Produto
    form_class = ProdutoForm
    template_name = "conteudos/produtor/produto_form.html"
    success_message = 'Produto "%(objeto)s" criado. Cadastre o conteúdo e publique.'

    def form_valid(self, form):
        form.instance.produtor = self.produtor
        return super().form_valid(form)

    def get_success_url(self):
        return _url_produto(self.object)


class ProdutoDoProdutorMixin(ProdutorRequeridoMixin):
    """Para views de um Produto (`pk` na URL) do produtor logado."""

    def get_queryset(self):
        return self.produtor.produtos.all()


class ProdutoGerenciarView(ProdutoDoProdutorMixin, DetailView):
    """Painel do produto: situação, pendências para publicar e o conteúdo."""

    template_name = "conteudos/produtor/produto_gerenciar.html"
    context_object_name = "produto"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        produto = self.object
        context["pendencias"] = produto.pendencias_para_publicar()
        context["arquivos"] = produto.arquivos.select_related("aula")
        if produto.eh_curso:
            aulas = Aula.objects.select_related("video")
            context["modulos"] = produto.modulos.prefetch_related(
                Prefetch("aulas", queryset=aulas, to_attr="aulas_do_modulo")
            )
        return context


class ProdutoEditarView(
    ProdutoDoProdutorMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    form_class = ProdutoForm
    template_name = "conteudos/produtor/produto_form.html"
    context_object_name = "produto"
    success_message = 'Produto "%(objeto)s" atualizado.'

    def get_success_url(self):
        return _url_produto(self.object)


class ProdutoPublicarView(ProdutoDoProdutorMixin, View):
    def post(self, request, pk):
        produto = get_object_or_404(self.get_queryset(), pk=pk)
        try:
            produto.publicar()
        except ValidationError as erro:
            messages.error(
                request, "Ainda não dá para publicar: " + " ".join(erro.messages)
            )
        else:
            messages.success(request, f'Produto "{produto}" publicado.')
        return redirect(_url_produto(produto))


class ProdutoDespublicarView(ProdutoDoProdutorMixin, View):
    def post(self, request, pk):
        produto = get_object_or_404(self.get_queryset(), pk=pk)
        produto.despublicar()
        messages.success(
            request,
            f'Produto "{produto}" voltou a rascunho. Quem comprou mantém o acesso.',
        )
        return redirect(_url_produto(produto))


class ProdutoExcluirView(ProdutoDoProdutorMixin, MensagemSucessoMixin, DeleteView):
    """Só produto sem venda nem posse: o acesso de quem comprou é
    vitalício. Com vendas, a tela orienta a despublicar."""

    template_name = "conteudos/produtor/produto_excluir.html"
    context_object_name = "produto"
    success_message = 'Produto "%(objeto)s" excluído.'

    def get_success_url(self):
        return reverse("produtor:produtos")

    def form_valid(self, form):
        if self.object.tem_vendas:
            messages.error(
                self.request,
                "Este produto já foi vendido e não pode ser excluído. "
                "Despublique-o para tirá-lo da venda.",
            )
            return redirect(_url_produto(self.object))
        return super().form_valid(form)


# Upload em partes (conteudos/envios.py). Respondem JSON ao
# envio_em_partes.js; não geram toast, que apareceria na próxima página
# fora de contexto: o resultado aparece na barra de progresso, e o toast
# vem ao salvar o form.


@method_decorator(
    ratelimit(key="user", rate="60/h", method="POST", block=True), name="post"
)
class EnvioCriarView(ProdutorRequeridoMixin, View):
    def post(self, request):
        try:
            tamanho = int(request.POST.get("tamanho", ""))
        except ValueError:
            tamanho = None
        try:
            envio = envios.criar_envio(
                request.user,
                request.POST.get("finalidade"),
                request.POST.get("nome"),
                tamanho,
            )
        except ValidationError as erro:
            return JsonResponse({"erro": erro.messages[0]}, status=400)
        return JsonResponse(
            {
                "id": str(envio.pk),
                "url_partes": reverse("produtor:envio_parte", kwargs={"pk": envio.pk}),
                "tamanho_parte": envios.TAMANHO_PARTE,
            },
            status=201,
        )


class EnvioParteView(ProdutorRequeridoMixin, View):
    def post(self, request, pk):
        parte = request.FILES.get("parte")
        try:
            inicio = int(request.POST.get("inicio", ""))
        except ValueError:
            inicio = None
        if parte is None or inicio is None:
            return JsonResponse({"erro": "Parte inválida."}, status=400)
        try:
            envio = envios.receber_parte(request.user, pk, inicio, parte)
        except Envio.DoesNotExist as erro:
            raise Http404 from erro
        except envios.InicioDivergente as divergencia:
            return JsonResponse({"recebido": divergencia.recebido}, status=409)
        except ValidationError as erro:
            return JsonResponse({"erro": erro.messages[0]}, status=400)
        return JsonResponse({"recebido": envio.recebido, "completo": envio.completo})
