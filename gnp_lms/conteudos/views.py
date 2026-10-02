import uuid

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.text import slugify
from gnp_lms.conteudos.mixins import ModuloUsuarioLiberadoMixin
from gnp_lms.conteudos.mixins import AulaUsuarioLiberadoMixin

from django.db.models import ProtectedError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView

from gnp_lms.conteudos.forms import ArquivoForm
from gnp_lms.conteudos.forms import AulaForm
from gnp_lms.conteudos.forms import ModuloForm
from gnp_lms.conteudos.forms import PacoteForm
from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import AulaArquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import ModuloArquivo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import Pacote
from gnp_lms.core.mixins import MensagemFormInvalidoMixin
from gnp_lms.core.mixins import MensagemSucessoMixin


def _gerar_slug_unico_arquivo(nome):
    """Gera um slug único para um Arquivo criado via bulk_create.

    bulk_create não chama Model.save(), então a geração automática de slug
    em Arquivo.save() nunca roda e o campo fica vazio — o que causa
    IntegrityError de unicidade a partir do segundo arquivo criado assim.
    Usamos um sufixo aleatório (em vez de só slugify(nome)) porque nome não
    é único: dois uploads podem ter o mesmo nome de arquivo original.
    """
    return f"{slugify(nome)[:80]}-{uuid.uuid4().hex[:8]}"


class ModuloListarView(ListView):
    model = Modulo
    template_name = "conteudos/modulo_listar.html"
    context_object_name = "modulos"


class ModuloListarAdminView(PermissionRequiredMixin, ListView):
    model = Modulo
    template_name = "conteudos/modulo_listar_admin.html"
    context_object_name = "modulos"
    permission_required = ["conteudos.view_modulo"]


class ModuloDetalharView(DetailView):
    model = Modulo
    template_name = "conteudos/modulo_detalhar.html"
    context_object_name = "modulo"
    permission_required = ["conteudos.view_modulo"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
            context["aulas_do_usuario"] = self.object.aulas.filter(
                aulas_usuarios__usuario=self.request.user,
            )
            context["possui_modulo"] = self.request.user.is_superuser or (
                ModuloUsuario.objects.filter(
                    usuario=self.request.user,
                    modulo=self.object,
                ).exists()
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


class ModuloUsuarioListarView(LoginRequiredMixin, ListView):
    model = Modulo
    template_name = "conteudos/modulo_usuario_listar.html"
    context_object_name = "modulos"

    def get_queryset(self):
        return Modulo.objects.filter(usuarios=self.request.user)


class ModuloUsuarioDetalharView(
    LoginRequiredMixin, ModuloUsuarioLiberadoMixin, DetailView
):
    model = ModuloUsuario
    template_name = "conteudos/modulo_usuario_detalhar.html"
    context_object_name = "modulo"


class AulaUsuarioListarView(LoginRequiredMixin, AulaUsuarioLiberadoMixin, ListView):
    model = Aula
    template_name = "conteudos/aula_usuario_listar.html"
    context_object_name = "aulas"


class AulaUsuarioEstudarView(LoginRequiredMixin, AulaUsuarioLiberadoMixin, DetailView):
    model = Aula  # Não tem necessidade de acessar AulaUsuario, pois a verificação de liberação já é feita pelo mixin AulaUsuarioLiberadoMixin
    template_name = "conteudos/aula_usuario_estudar.html"
    context_object_name = "aula"


class AulaListarAdminView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    model = Aula
    template_name = "conteudos/aula_listar_admin.html"
    context_object_name = "aulas"
    permission_required = ["conteudos.view_aula"]


class AulaDetalharView(LoginRequiredMixin, AulaUsuarioLiberadoMixin, DetailView):
    model = Aula
    template_name = "conteudos/aula_detalhar.html"
    context_object_name = "aula"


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
        initial["video"] = aula.videos.first() if aula.videos.exists() else None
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
        videos_remover_ids = self.request.POST.getlist("videos_remover")
        if videos_remover_ids:
            videos_remover = Video.objects.filter(
                pk__in=videos_remover_ids,
                aula=self.object,
            )
            for video_remover in videos_remover:
                video_remover.video_url.delete(save=False)
            videos_remover.delete()
        video = self.request.FILES.get("video")
        if video:
            Video.objects.create(
                aula=self.object,
                nome=video.name,
                video_url=video,
            )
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
