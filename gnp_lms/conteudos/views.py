import math
import mimetypes
import posixpath
import re
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.decorators import method_decorator
from django.utils.text import slugify
from gnp_lms.conteudos.acesso import posse_do_pacote
from gnp_lms.conteudos.mixins import ModuloUsuarioLiberadoMixin
from gnp_lms.conteudos.mixins import ProdutoDetalharMixin
from gnp_lms.conteudos.mixins import AulaUsuarioLiberadoMixin

from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import TemplateView
from django.views.generic import UpdateView
from django.views.generic import View
from django_ratelimit.decorators import ratelimit

from gnp_lms.conteudos.forms import ArquivoForm
from gnp_lms.conteudos.forms import AulaForm
from gnp_lms.conteudos.forms import ModuloForm
from gnp_lms.conteudos.forms import PacoteForm
from gnp_lms.conteudos.midia_protegida import assinar_url
from gnp_lms.conteudos.midia_protegida import pode_assistir_aula
from gnp_lms.conteudos.midia_protegida import pode_baixar_arquivo
from gnp_lms.conteudos.midia_protegida import resposta_midia_protegida
from gnp_lms.conteudos.midia_protegida import url_assinada_valida
from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import AulaArquivo
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import ModuloArquivo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.models import Progresso
from gnp_lms.conteudos.progresso import anotar_progresso_aulas
from gnp_lms.conteudos.progresso import anotar_progresso_modulos
from gnp_lms.conteudos.progresso import marcar_concluida
from gnp_lms.conteudos.progresso import registrar_posicao
from gnp_lms.conteudos.progresso import video_mensuravel
from gnp_lms.core.mixins import MensagemFormInvalidoMixin
from gnp_lms.core.mixins import MensagemSucessoMixin

# Nome dos segmentos gerados por conteudos.tasks.gerar_hls_video. Só nomes
# nesse formato saem da playlist ou são aceitos na URL do segmento.
SEGMENTO_HLS_RE = re.compile(r"^seg_\d{5,}\.ts$")


def _gerar_slug_unico_arquivo(nome):
    """Gera um slug único para um Arquivo criado via bulk_create.

    bulk_create não chama Model.save(), então a geração automática de slug
    em Arquivo.save() nunca roda e o campo fica vazio — o que causa
    IntegrityError de unicidade a partir do segundo arquivo criado assim.
    Usamos um sufixo aleatório (em vez de só slugify(nome)) porque nome não
    é único: dois uploads podem ter o mesmo nome de arquivo original.
    """
    return f"{slugify(nome)[:80]}-{uuid.uuid4().hex[:8]}"


class ModuloListarAdminView(PermissionRequiredMixin, ListView):
    model = Modulo
    template_name = "conteudos/modulo_listar_admin.html"
    context_object_name = "modulos"
    permission_required = ["conteudos.view_modulo"]


class ModuloDetalharView(ProdutoDetalharMixin, DetailView):
    queryset = Modulo.objects.com_promocao()
    template_name = "conteudos/modulo_detalhar.html"
    context_object_name = "modulo"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        aulas = self.object.aulas.select_related("video").order_by("pk")
        context["aulas"] = aulas
        if self.request.user.is_authenticated:
            context["aulas"] = anotar_progresso_aulas(aulas, self.request.user)
            context["aulas_do_usuario"] = self.object.aulas.filter(
                aulas_usuarios__usuario=self.request.user,
            )
            context["progresso_modulo"] = anotar_progresso_modulos(
                Modulo.objects.filter(pk=self.object.pk), self.request.user
            ).get()
            context["possui_modulo"] = self.request.user.is_superuser or (
                ModuloUsuario.objects.filter(
                    usuario=self.request.user,
                    modulo=self.object,
                ).exists()
            )
        return context


class ArquivoDetalharView(ProdutoDetalharMixin, DetailView):
    """Página pública do arquivo (issue #248). O caminho do arquivo protegido
    nunca vai para o HTML: quem pode baixar recebe o link estável
    `conteudos:arquivo_baixar`, que confere a posse a cada clique."""

    queryset = Arquivo.objects.com_promocao()
    template_name = "conteudos/arquivo_detalhar.html"
    context_object_name = "arquivo"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "possui_arquivo": pode_baixar_arquivo(self.request.user, self.object),
                "modulos": self.object.modulos.a_venda().order_by("nome"),
                "pacotes": self.object.pacotes.a_venda().order_by("nome"),
            }
        )
        return context


class PacoteDetalharView(ProdutoDetalharMixin, DetailView):
    """Página pública do pacote (issue #248). Cada item vira link só se tiver
    página visível para o usuário (à venda ou já possuído); os que ele já tem
    ganham um selo, e quem já tem tudo não vê a compra."""

    queryset = Pacote.objects.com_promocao()
    template_name = "conteudos/pacote_detalhar.html"
    context_object_name = "pacote"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        modulos = list(self.object.modulos.order_by("nome"))
        arquivos = list(self.object.arquivos.order_by("nome"))
        modulos_pks, arquivos_pks, possui_pacote = posse_do_pacote(
            self.request.user, self.object, modulos, arquivos
        )
        for itens, possuidos in ((modulos, modulos_pks), (arquivos, arquivos_pks)):
            for item in itens:
                item.possuido = item.pk in possuidos
                item.com_pagina = item.a_venda or item.possuido
        context.update(
            {
                "modulos": modulos,
                "arquivos": arquivos,
                "possui_pacote": possui_pacote,
            }
        )
        return context


class ModuloCriarView(
    PermissionRequiredMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, CreateView
):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_listar_admin")
    permission_required = ["conteudos.add_modulo"]
    success_message = 'Módulo "%(objeto)s" criado com sucesso.'


class ModuloAtualizarView(
    PermissionRequiredMixin, MensagemFormInvalidoMixin, UpdateView
):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_listar_admin")
    permission_required = ["conteudos.change_modulo"]

    def get_initial(self):
        initial = super().get_initial()
        modulo = self.get_object()
        initial["arquivos"] = modulo.arquivos.all()
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        quantidade_removida = 0
        arquivos_remover_ids = self.request.POST.getlist("arquivos_remover")
        if arquivos_remover_ids:
            arquivos_remover = Arquivo.objects.filter(
                pk__in=arquivos_remover_ids,
                modulo_arquivos__modulo=self.object,
            )
            for arquivo in arquivos_remover:
                arquivo.arquivo_url.delete(save=False)
                quantidade_removida += 1
            arquivos_remover.delete()
        arquivos = self.request.FILES.getlist("arquivos")
        if arquivos:
            lista_arquivos = []
            for arquivo in arquivos:
                lista_arquivos.append(
                    Arquivo(
                        nome=arquivo.name,
                        slug=_gerar_slug_unico_arquivo(arquivo.name),
                        arquivo_url=arquivo,
                    )
                )
            arquivos_criados = Arquivo.objects.bulk_create(lista_arquivos)
            modulos_arquivos_lista = []
            for arquivo_criado in arquivos_criados:
                modulos_arquivos_lista.append(
                    ModuloArquivo(modulo=self.object, arquivo=arquivo_criado)
                )
            ModuloArquivo.objects.bulk_create(modulos_arquivos_lista)
        # Mensagem montada aqui (e não via MensagemSucessoMixin) para poder
        # informar quantos arquivos foram efetivamente removidos.
        mensagem = f'Módulo "{self.object}" atualizado com sucesso.'
        if quantidade_removida == 1:
            mensagem += " 1 arquivo removido."
        elif quantidade_removida > 1:
            mensagem += f" {quantidade_removida} arquivos removidos."
        messages.success(self.request, mensagem)
        return response


class ModuloExcluirView(PermissionRequiredMixin, MensagemSucessoMixin, DeleteView):
    model = Modulo
    template_name = "conteudos/modulo_excluir.html"
    success_url = reverse_lazy("conteudos:modulo_listar_admin")
    permission_required = ["conteudos.delete_modulo"]
    success_message = 'Módulo "%(objeto)s" excluído com sucesso.'


class MeusConteudosView(LoginRequiredMixin, TemplateView):
    """Tudo o que o usuário possui: módulos, aulas (agrupadas por módulo) e
    arquivos liberados pelo ArquivoUsuario (compra avulsa ou via pacote).
    Material anexado a aula/módulo aparece dentro deles. Staff e superuser
    também só veem o que possuem; a visão completa fica no admin."""

    template_name = "conteudos/meus_conteudos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        context["modulos"] = anotar_progresso_modulos(
            Modulo.objects.filter(usuarios_liberados__usuario=usuario)
            .distinct()
            .order_by("nome"),
            usuario,
        )
        context["aulas"] = anotar_progresso_aulas(
            Aula.objects.filter(aulas_usuarios__usuario=usuario)
            .select_related("modulo")
            .order_by("modulo__nome", "modulo_id", "pk"),
            usuario,
        )
        context["arquivos"] = (
            Arquivo.objects.filter(usuarios_liberados__usuario=usuario)
            .distinct()
            .order_by("nome")
        )
        return context


class ModuloUsuarioDetalharView(
    LoginRequiredMixin, ModuloUsuarioLiberadoMixin, DetailView
):
    model = ModuloUsuario
    template_name = "conteudos/modulo_usuario_detalhar.html"
    context_object_name = "modulo"


class AulaUsuarioEstudarView(LoginRequiredMixin, AulaUsuarioLiberadoMixin, DetailView):
    model = Aula  # Não tem necessidade de acessar AulaUsuario, pois a verificação de liberação já é feita pelo mixin AulaUsuarioLiberadoMixin
    template_name = "conteudos/aula_usuario_estudar.html"
    context_object_name = "aula"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        aula = self.object
        usuario = self.request.user
        context["aulas_do_modulo"] = anotar_progresso_aulas(
            aula.modulo.aulas.select_related("video").order_by("pk"), usuario
        )
        # O superuser assiste qualquer aula, mas só registra progresso nas
        # que possui.
        context["registra_progresso"] = AulaUsuario.objects.filter(
            usuario=usuario, aula=aula
        ).exists()
        context["progresso"] = Progresso.objects.filter(
            usuario=usuario, aula=aula
        ).first()
        context["video_mensuravel"] = video_mensuravel(aula)
        return context


def _aula_do_usuario(request, pk):
    return get_object_or_404(
        Aula.objects.select_related("video"),
        pk=pk,
        aulas_usuarios__usuario=request.user,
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


class AulaListarAdminView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    model = Aula
    template_name = "conteudos/aula_listar_admin.html"
    context_object_name = "aulas"
    permission_required = ["conteudos.view_aula"]


class AulaDetalharView(LoginRequiredMixin, AulaUsuarioLiberadoMixin, DetailView):
    model = Aula
    template_name = "conteudos/aula_detalhar.html"
    context_object_name = "aula"


def _salvar_video_enviado(aula, request):
    """Um vídeo enviado substitui o atual da aula (há no máximo um)."""
    video = request.FILES.get("video")
    if video:
        # Os arquivos (original e HLS) do antigo saem no post_delete de Video.
        Video.objects.filter(aula=aula).delete()
        Video.objects.create(aula=aula, nome=video.name, video_url=video)


class AulaCriarView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    CreateView,
):
    model = Aula
    template_name = "conteudos/aula_form.html"
    form_class = AulaForm
    success_url = reverse_lazy("conteudos:aula_listar_admin")
    permission_required = ["conteudos.add_aula"]
    success_message = 'Aula "%(objeto)s" criada com sucesso.'

    def form_valid(self, form):
        response = super().form_valid(form)
        _salvar_video_enviado(self.object, self.request)
        return response


class AulaUpdateView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    model = Aula
    template_name = "conteudos/aula_form.html"
    form_class = AulaForm
    success_url = reverse_lazy("conteudos:aula_listar_admin")
    permission_required = ["conteudos.change_aula"]
    success_message = 'Aula "%(objeto)s" atualizada com sucesso.'

    def get_initial(self):
        initial = super().get_initial()
        aula = self.get_object()
        initial["arquivos"] = aula.arquivos.all()
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        arquivos_remover_ids = self.request.POST.getlist("arquivos_remover")
        if arquivos_remover_ids:
            arquivos_remover = Arquivo.objects.filter(
                pk__in=arquivos_remover_ids,
                aula_arquivos__aula=self.object,
            )
            for arquivo in arquivos_remover:
                arquivo.arquivo_url.delete(save=False)
            arquivos_remover.delete()
        arquivos = self.request.FILES.getlist("arquivos")
        if arquivos:
            lista_arquivos = []
            for arquivo in arquivos:
                lista_arquivos.append(
                    Arquivo(
                        nome=arquivo.name,
                        slug=_gerar_slug_unico_arquivo(arquivo.name),
                        arquivo_url=arquivo,
                    )
                )
            arquivos_criados = Arquivo.objects.bulk_create(lista_arquivos)
            aulas_arquivos_lista = []
            for arquivo_criado in arquivos_criados:
                aulas_arquivos_lista.append(
                    AulaArquivo(aula=self.object, arquivo=arquivo_criado)
                )
            AulaArquivo.objects.bulk_create(aulas_arquivos_lista)
        if self.request.POST.get("video_remover"):
            # Os arquivos (original e HLS) saem no post_delete de Video.
            Video.objects.filter(aula=self.object).delete()
        _salvar_video_enviado(self.object, self.request)
        return response


class AulaExcluirView(
    LoginRequiredMixin, PermissionRequiredMixin, MensagemSucessoMixin, DeleteView
):
    model = Aula
    template_name = "conteudos/aula_excluir.html"
    success_url = reverse_lazy("conteudos:aula_listar_admin")
    permission_required = ["conteudos.delete_aula"]
    success_message = 'Aula "%(objeto)s" excluída com sucesso.'


class ArquivoListarAdminView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    model = Arquivo
    template_name = "conteudos/arquivo_listar_admin.html"
    context_object_name = "arquivos"
    permission_required = ["conteudos.view_arquivo"]


class ArquivoCriarView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    CreateView,
):
    model = Arquivo
    template_name = "conteudos/arquivo_form.html"
    form_class = ArquivoForm
    success_url = reverse_lazy("conteudos:arquivo_listar_admin")
    permission_required = ["conteudos.add_arquivo"]
    success_message = 'Arquivo "%(objeto)s" criado com sucesso.'

    def form_valid(self, form):
        response = super().form_valid(form)
        self.object.modulos.set(form.cleaned_data["modulos"])
        self.object.aulas.set(form.cleaned_data["aulas"])
        return response


class ArquivoAtualizarView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    model = Arquivo
    template_name = "conteudos/arquivo_form.html"
    form_class = ArquivoForm
    success_url = reverse_lazy("conteudos:arquivo_listar_admin")
    permission_required = ["conteudos.change_arquivo"]
    success_message = 'Arquivo "%(objeto)s" atualizado com sucesso.'

    def get_initial(self):
        initial = super().get_initial()
        arquivo = self.get_object()
        initial["modulos"] = arquivo.modulos.all()
        initial["aulas"] = arquivo.aulas.all()
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        self.object.modulos.set(form.cleaned_data["modulos"])
        self.object.aulas.set(form.cleaned_data["aulas"])
        return response


class ArquivoExcluirView(
    LoginRequiredMixin, PermissionRequiredMixin, MensagemSucessoMixin, DeleteView
):
    model = Arquivo
    template_name = "conteudos/arquivo_excluir.html"
    success_url = reverse_lazy("conteudos:arquivo_listar_admin")
    permission_required = ["conteudos.delete_arquivo"]
    success_message = 'Arquivo "%(objeto)s" excluído com sucesso.'

    def form_valid(self, form):
        self.object.arquivo_url.delete(save=False)
        return super().form_valid(form)


class PacoteListarAdminView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    model = Pacote
    template_name = "conteudos/pacote_listar_admin.html"
    context_object_name = "pacotes"
    permission_required = ["conteudos.view_pacote"]

    def get_queryset(self):
        return Pacote.objects.prefetch_related("modulos", "arquivos").order_by("nome")


class PacoteItensMixin:
    """Sincroniza os módulos/arquivos escolhidos no PacoteForm com o pacote."""

    def form_valid(self, form):
        response = super().form_valid(form)
        self.object.modulos.set(form.cleaned_data["modulos"])
        self.object.arquivos.set(form.cleaned_data["arquivos"])
        return response


class PacoteCriarView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    PacoteItensMixin,
    CreateView,
):
    model = Pacote
    template_name = "conteudos/pacote_form.html"
    form_class = PacoteForm
    success_url = reverse_lazy("conteudos:pacote_listar_admin")
    permission_required = ["conteudos.add_pacote"]
    success_message = 'Pacote "%(objeto)s" criado com sucesso.'


class PacoteAtualizarView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    PacoteItensMixin,
    UpdateView,
):
    model = Pacote
    template_name = "conteudos/pacote_form.html"
    form_class = PacoteForm
    success_url = reverse_lazy("conteudos:pacote_listar_admin")
    permission_required = ["conteudos.change_pacote"]
    success_message = 'Pacote "%(objeto)s" atualizado com sucesso.'

    def get_initial(self):
        initial = super().get_initial()
        initial["modulos"] = self.object.modulos.all()
        initial["arquivos"] = self.object.arquivos.all()
        return initial


class PacoteExcluirView(
    LoginRequiredMixin, PermissionRequiredMixin, MensagemSucessoMixin, DeleteView
):
    model = Pacote
    template_name = "conteudos/pacote_excluir.html"
    success_url = reverse_lazy("conteudos:pacote_listar_admin")
    permission_required = ["conteudos.delete_pacote"]
    success_message = 'Pacote "%(objeto)s" excluído com sucesso.'

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            messages.error(
                self.request,
                "Este pacote já está em pedidos, carrinhos ou promoções e não "
                "pode ser excluído. Desative-o para tirá-lo da venda.",
            )
            return redirect("conteudos:pacote_listar_admin")


# Mídia protegida (issue #195) — ver gnp_lms/conteudos/midia_protegida.py.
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
