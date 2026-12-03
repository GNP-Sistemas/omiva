import math
import mimetypes
import posixpath
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.http import Http404
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.generic import DetailView
from django.views.generic import TemplateView
from django.views.generic import View
from django_ratelimit.decorators import ratelimit

from omiva.conteudos.acesso import filtro_conteudo_acessivel
from omiva.conteudos.acesso import pode_acessar_conteudo
from omiva.conteudos.acesso import pode_ver_produto
from omiva.conteudos.acesso import possui_produto
from omiva.conteudos.midia_protegida import assinar_url
from omiva.conteudos.midia_protegida import pode_assistir_aula
from omiva.conteudos.midia_protegida import pode_baixar_arquivo
from omiva.conteudos.midia_protegida import resposta_midia_protegida
from omiva.conteudos.midia_protegida import url_assinada_valida
from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Produto
from omiva.conteudos.models import Progresso
from omiva.conteudos.models import Video
from omiva.conteudos.progresso import anotar_progresso_aulas
from omiva.conteudos.progresso import anotar_progresso_produtos
from omiva.conteudos.progresso import marcar_concluida
from omiva.conteudos.progresso import registrar_posicao
from omiva.conteudos.progresso import video_mensuravel

# Nome dos segmentos gerados por conteudos.tasks.gerar_hls_video. Só nomes
# nesse formato saem da playlist ou são aceitos na URL do segmento.
SEGMENTO_HLS_RE = re.compile(r"^seg_\d{5,}\.ts$")


def _modulos_com_aulas(produto, usuario):
    """Módulos do curso, em ordem, com as aulas (e o progresso do usuário
    nelas, se logado) já carregadas em `aulas_do_modulo`."""
    aulas = Aula.objects.select_related("video").prefetch_related("arquivos")
    if usuario.is_authenticated:
        aulas = anotar_progresso_aulas(aulas, usuario)
    return produto.modulos.prefetch_related(
        Prefetch("aulas", queryset=aulas, to_attr="aulas_do_modulo")
    )


class ProdutoDetalharView(DetailView):
    """Página pública do produto. 404 para quem não pode vê-lo (regra em
    acesso.py). O caminho dos arquivos protegidos nunca vai para o HTML:
    quem pode baixar recebe o link estável `conteudos:arquivo_baixar`, que
    confere a posse a cada clique."""

    model = Produto
    template_name = "conteudos/produto_detalhar.html"
    context_object_name = "produto"
    queryset = Produto.objects.select_related("produtor__usuario")

    def get_object(self, queryset=None):
        produto = super().get_object(queryset)
        if not pode_ver_produto(self.request.user, produto):
            raise Http404
        return produto

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        produto = self.object
        usuario = self.request.user
        possui = possui_produto(usuario, produto)
        context.update(
            {
                "possui_produto": possui,
                "acessa_conteudo": pode_acessar_conteudo(usuario, produto),
                "arquivos_do_produto": produto.arquivos.filter(aula__isnull=True),
            }
        )
        if produto.eh_curso:
            context["modulos"] = _modulos_com_aulas(produto, usuario)
            if possui:
                context["progresso_produto"] = anotar_progresso_produtos(
                    Produto.objects.filter(pk=produto.pk), usuario
                ).get()
        return context


class MeusConteudosView(LoginRequiredMixin, TemplateView):
    """Os produtos que o usuário possui, com o progresso dos cursos. Staff
    e superuser também só veem o que possuem; a visão completa fica no
    admin."""

    template_name = "conteudos/meus_conteudos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        possuidos = Produto.objects.filter(posses__usuario=usuario).order_by(
            "nome", "pk"
        )
        context["cursos"] = anotar_progresso_produtos(
            possuidos.filter(tipo=Produto.Tipo.CURSO), usuario
        )
        context["ebooks"] = possuidos.filter(tipo=Produto.Tipo.EBOOK).prefetch_related(
            "arquivos"
        )
        return context


class AulaUsuarioEstudarView(LoginRequiredMixin, DetailView):
    """Aula de um curso que o usuário acessa (a equipe, o dono e quem o
    possui; regra em acesso.py). Os demais recebem 404."""

    model = Aula
    template_name = "conteudos/aula_usuario_estudar.html"
    context_object_name = "aula"

    def get_queryset(self):
        return (
            Aula.objects.select_related("modulo__produto__produtor", "video")
            .prefetch_related("arquivos")
            .filter(filtro_conteudo_acessivel(self.request.user, "modulo__produto"))
            .distinct()
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        aula = self.object
        usuario = self.request.user
        produto = aula.modulo.produto
        context["produto"] = produto
        context["modulos"] = _modulos_com_aulas(produto, usuario)
        # A equipe e o dono assistem, mas só registra progresso quem possui.
        context["registra_progresso"] = possui_produto(usuario, produto)
        context["progresso"] = Progresso.objects.filter(
            usuario=usuario, aula=aula
        ).first()
        context["video_mensuravel"] = video_mensuravel(aula)
        return context


def _aula_do_usuario(request, pk):
    """Aula de um produto que o usuário possui: só a posse registra
    progresso (a equipe e o dono assistem sem registrar)."""
    return get_object_or_404(
        Aula.objects.select_related("video"),
        pk=pk,
        modulo__produto__posses__usuario=request.user,
    )


@method_decorator(
    ratelimit(key="user", rate="30/m", method="POST", block=True), name="post"
)
class AulaProgressoRegistrarView(LoginRequiredMixin, View):
    """Recebe a posição do player (progresso_aula.js), em segundos."""

    def post(self, request, pk):
        aula = _aula_do_usuario(request, pk)
        try:
            posicao = float(request.POST.get("posicao", ""))
        except ValueError:
            posicao = math.nan
        if not math.isfinite(posicao):
            return HttpResponseBadRequest()
        try:
            registrar_posicao(request.user, aula, int(posicao))
        except ValueError:  # aula sem vídeo mensurável
            return HttpResponseBadRequest()
        return HttpResponse(status=204)


@method_decorator(
    ratelimit(key="user", rate="10/m", method="POST", block=True), name="post"
)
class AulaConcluirView(LoginRequiredMixin, View):
    """Conclusão manual de aula sem vídeo mensurável."""

    def post(self, request, pk):
        aula = _aula_do_usuario(request, pk)
        try:
            marcar_concluida(request.user, aula)
        except ValueError:
            messages.error(request, "Esta aula é concluída assistindo ao vídeo.")
        else:
            messages.success(request, "Aula marcada como concluída.")
        return redirect("conteudos:aula_usuario_estudar", pk=aula.pk)


# Mídia protegida: ver omiva/conteudos/midia_protegida.py.
# Nenhuma destas views redireciona para o login: são chamadas pelo player e
# por links já assinados, então anônimo e não comprador recebem 403.


def _exigir_requisicao_de_midia_valida(request):
    if not request.user.is_authenticated or not url_assinada_valida(request):
        raise PermissionDenied


def playlist_hls(request, pk):
    """Playlist HLS do vídeo, com cada segmento numa URL assinada nova.

    Não é assinada em si: vale enquanto a sessão tiver acesso à aula. O
    player busca esta URL de novo quando as dos segmentos expiram.
    """
    if not request.user.is_authenticated:
        raise PermissionDenied
    video = get_object_or_404(Video, pk=pk)
    if not pode_assistir_aula(request.user, video.aula_id):
        raise PermissionDenied
    if not video.hls_pronto:
        raise Http404

    storage = video.video_url.storage
    with storage.open(posixpath.join(video.diretorio_hls, Video.PLAYLIST_HLS)) as f:
        linhas = f.read().decode().splitlines()

    playlist = []
    for linha in linhas:
        if linha and not linha.startswith("#"):
            if not SEGMENTO_HLS_RE.match(linha):
                raise Http404
            linha = assinar_url(
                request, reverse("midia_protegida:segmento_hls", args=[pk, linha])
            )
        playlist.append(linha)

    response = HttpResponse(
        "\n".join(playlist) + "\n", content_type="application/vnd.apple.mpegurl"
    )
    response["Cache-Control"] = "private, no-store"
    return response


def segmento_hls(request, pk, segmento):
    _exigir_requisicao_de_midia_valida(request)
    video = get_object_or_404(Video, pk=pk)
    if not pode_assistir_aula(request.user, video.aula_id):
        raise PermissionDenied
    if not video.hls_pronto or not SEGMENTO_HLS_RE.match(segmento):
        raise Http404
    return resposta_midia_protegida(
        posixpath.join(video.diretorio_hls, segmento), content_type="video/mp2t"
    )


@login_required
def arquivo_baixar(request, pk):
    """Link estável dos templates: confere a posse e redireciona para a URL
    assinada (curta) que de fato entrega o arquivo."""
    arquivo = get_object_or_404(Arquivo, pk=pk)
    if not pode_baixar_arquivo(request.user, arquivo):
        raise PermissionDenied
    return redirect(
        assinar_url(request, reverse("midia_protegida:arquivo", args=[arquivo.pk]))
    )


def arquivo_servir(request, pk):
    _exigir_requisicao_de_midia_valida(request)
    arquivo = get_object_or_404(Arquivo, pk=pk)
    if not pode_baixar_arquivo(request.user, arquivo):
        raise PermissionDenied
    content_type, _ = mimetypes.guess_type(arquivo.arquivo_url.name)
    return resposta_midia_protegida(
        arquivo.arquivo_url.name,
        content_type=content_type or "application/octet-stream",
        nome_download=arquivo.nome_download,
    )
