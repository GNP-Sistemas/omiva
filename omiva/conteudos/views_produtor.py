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
from omiva.conteudos.forms import ArquivoForm
from omiva.conteudos.forms import AulaForm
from omiva.conteudos.forms import ModuloForm
from omiva.conteudos.forms import ProdutoForm
from omiva.conteudos.forms import parcelas_max_do_gateway
from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Envio
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.models import Video
from omiva.conteudos.ordenacao import mover
from omiva.conteudos.ordenacao import proxima_ordem
from omiva.conteudos.tasks import gerar_hls_video
from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.core.mixins import MensagemSucessoMixin
from omiva.financeiro.services import simular_sem_juros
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

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["simulacao_sem_juros"] = simular_sem_juros(
            self.object.preco, parcelas_max_do_gateway()
        )
        return context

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


# Módulos


class ModuloCriarView(
    ProdutorRequeridoMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, CreateView
):
    model = Modulo
    form_class = ModuloForm
    template_name = "conteudos/produtor/modulo_form.html"
    success_message = 'Módulo "%(objeto)s" criado.'

    def get_produto(self):
        return get_object_or_404(
            self.produtor.produtos,
            pk=self.kwargs["produto_pk"],
            tipo=Produto.Tipo.CURSO,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.get_produto()
        return context

    def form_valid(self, form):
        produto = self.get_produto()
        form.instance.produto = produto
        form.instance.ordem = proxima_ordem(produto.modulos.all())
        return super().form_valid(form)

    def get_success_url(self):
        return _url_produto(self.object.produto)


class ModuloDoProdutorMixin(ProdutorRequeridoMixin):
    def get_queryset(self):
        return Modulo.objects.filter(produto__produtor=self.produtor).select_related(
            "produto"
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.object.produto
        return context

    def get_success_url(self):
        return _url_produto(self.object.produto)


class ModuloEditarView(
    ModuloDoProdutorMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    form_class = ModuloForm
    template_name = "conteudos/produtor/modulo_form.html"
    success_message = 'Módulo "%(objeto)s" atualizado.'


class ModuloExcluirView(ModuloDoProdutorMixin, MensagemSucessoMixin, DeleteView):
    template_name = "conteudos/produtor/modulo_excluir.html"
    success_message = 'Módulo "%(objeto)s" excluído, com as aulas dele.'


class ModuloMoverView(ModuloDoProdutorMixin, View):
    def post(self, request, pk):
        modulo = get_object_or_404(self.get_queryset(), pk=pk)
        if mover(modulo, modulo.produto.modulos.all(), request.POST.get("direcao")):
            messages.success(request, f'Módulo "{modulo}" reposicionado.')
        else:
            messages.info(request, f'O módulo "{modulo}" já está no limite.')
        return redirect(_url_produto(modulo.produto))


# Aulas


class _AulaFormMixin:
    form_class = AulaForm
    template_name = "conteudos/produtor/aula_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(produto=self.get_produto(), usuario=self.request.user)
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.get_produto()
        context["regras_envio"] = envios.regras(Envio.Finalidade.VIDEO)
        return context

    def get_success_url(self):
        return _url_produto(self.get_produto())


class AulaCriarView(
    ProdutorRequeridoMixin,
    _AulaFormMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    CreateView,
):
    model = Aula
    success_message = 'Aula "%(objeto)s" criada.'

    def get_modulo(self):
        return get_object_or_404(
            Modulo.objects.select_related("produto"),
            pk=self.kwargs["modulo_pk"],
            produto__produtor=self.produtor,
        )

    def get_produto(self):
        return self.get_modulo().produto

    def get_initial(self):
        return {"modulo": self.get_modulo()}


class AulaDoProdutorMixin(ProdutorRequeridoMixin):
    def get_queryset(self):
        return Aula.objects.filter(
            modulo__produto__produtor=self.produtor
        ).select_related("modulo__produto")

    def get_produto(self):
        return self.object.modulo.produto


class AulaEditarView(
    AulaDoProdutorMixin,
    _AulaFormMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    success_message = 'Aula "%(objeto)s" atualizada.'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["video"] = Video.objects.filter(aula=self.object).first()
        return context


class AulaExcluirView(AulaDoProdutorMixin, MensagemSucessoMixin, DeleteView):
    template_name = "conteudos/produtor/aula_excluir.html"
    success_message = 'Aula "%(objeto)s" excluída.'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.get_produto()
        return context

    def get_success_url(self):
        return _url_produto(self.get_produto())


class AulaMoverView(AulaDoProdutorMixin, View):
    def post(self, request, pk):
        aula = get_object_or_404(self.get_queryset(), pk=pk)
        irmas = Aula.objects.filter(modulo=aula.modulo).order_by("ordem", "pk")
        if mover(aula, irmas, request.POST.get("direcao")):
            messages.success(request, f'Aula "{aula}" reposicionada.')
        else:
            messages.info(request, f'A aula "{aula}" já está no limite do módulo.')
        return redirect(_url_produto(aula.modulo.produto))


class VideoReprocessarView(ProdutorRequeridoMixin, View):
    """Gera o HLS de novo de um vídeo que deu erro."""

    def post(self, request, pk):
        video = get_object_or_404(
            Video.objects.select_related("aula__modulo__produto"),
            aula__pk=pk,
            aula__modulo__produto__produtor=self.produtor,
        )
        if video.status_hls != Video.StatusHLS.ERRO:
            messages.info(request, "Só um vídeo com erro é processado de novo.")
        else:
            Video.objects.filter(pk=video.pk).update(
                status_hls=Video.StatusHLS.PENDENTE
            )
            gerar_hls_video.delay(video.pk)
            messages.success(
                request, f'O vídeo da aula "{video.aula}" voltou para a fila.'
            )
        return redirect(_url_produto(video.aula.modulo.produto))


# Arquivos


class _ArquivoFormMixin:
    form_class = ArquivoForm
    template_name = "conteudos/produtor/arquivo_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(produto=self.get_produto(), usuario=self.request.user)
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.get_produto()
        context["regras_envio"] = envios.regras(Envio.Finalidade.ARQUIVO)
        return context

    def get_success_url(self):
        return _url_produto(self.get_produto())


class ArquivoCriarView(
    ProdutorRequeridoMixin,
    _ArquivoFormMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    CreateView,
):
    model = Arquivo
    success_message = 'Arquivo "%(objeto)s" enviado.'

    def get_produto(self):
        return get_object_or_404(self.produtor.produtos, pk=self.kwargs["produto_pk"])


class ArquivoDoProdutorMixin(ProdutorRequeridoMixin):
    def get_queryset(self):
        return Arquivo.objects.filter(produto__produtor=self.produtor).select_related(
            "produto"
        )

    def get_produto(self):
        return self.object.produto


class ArquivoEditarView(
    ArquivoDoProdutorMixin,
    _ArquivoFormMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    success_message = 'Arquivo "%(objeto)s" atualizado.'


class ArquivoExcluirView(ArquivoDoProdutorMixin, MensagemSucessoMixin, DeleteView):
    template_name = "conteudos/produtor/arquivo_excluir.html"
    success_message = 'Arquivo "%(objeto)s" excluído.'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["produto"] = self.get_produto()
        return context

    def get_success_url(self):
        return _url_produto(self.get_produto())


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
