from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView

from gnp_lms.conteudos.forms import AulaForm
from gnp_lms.conteudos.forms import ModuloForm
from gnp_lms.conteudos.models import Aula, Video, Arquivo, AulaArquivo
from gnp_lms.conteudos.models import Modulo


class ModuloListarView(ListView):
    model = Modulo
    template_name = "conteudos/modulo_listar.html"
    context_object_name = "modulos"


class ModuloListarAdminView(ListView):
    model = Modulo
    template_name = "conteudos/modulo_listar_admin.html"
    context_object_name = "modulos"


class ModuloDetalharView(DetailView):
    model = Modulo
    template_name = "conteudos/modulo_detalhar.html"
    context_object_name = "modulo"


class ModuloCriarView(CreateView):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_listar")


class ModuloAtualizarView(UpdateView):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_listar")


class ModuloExcluirView(DeleteView):
    model = Modulo
    template_name = "conteudos/modulo_excluir.html"
    success_url = reverse_lazy("conteudos:modulo_listar")


class AulaListarView(ListView):
    model = Aula
    template_name = "conteudos/aula_listar.html"
    context_object_name = "aulas"


class AulaListarAdminView(ListView):
    model = Aula
    template_name = "conteudos/aula_listar_admin.html"
    context_object_name = "aulas"


class AulaDetalharView(DetailView):
    model = Aula
    template_name = "conteudos/aula_detalhar.html"
    context_object_name = "aula"


class AulaCriarView(CreateView):
    model = Aula
    template_name = "conteudos/aula_form.html"
    form_class = AulaForm
    success_url = reverse_lazy("conteudos:aula_listar_admin")


class AulaUpdateView(UpdateView):
    model = Aula
    template_name = "conteudos/aula_form.html"
    form_class = AulaForm
    success_url = reverse_lazy("conteudos:aula_listar_admin")

    def get_initial(self):
        initial = super().get_initial()
        aula = self.get_object()
        initial["arquivos"] = aula.arquivos.all()
        initial["video"] = aula.videos.first() if aula.videos.exists() else None
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        arquivos = self.request.FILES.getlist("arquivos")
        if arquivos:
            lista_arquivos = []
            for arquivo in arquivos:
                lista_arquivos.append(Arquivo(nome=arquivo.name, arquivo_url=arquivo))
            arquivos_criados = Arquivo.objects.bulk_create(lista_arquivos)
            aulas_arquivos_lista = []
            for arquivo_criado in arquivos_criados:
                aulas_arquivos_lista.append(
                    AulaArquivo(aula=self.object, arquivo=arquivo_criado)
                )
            AulaArquivo.objects.bulk_create(aulas_arquivos_lista)
        video = self.request.FILES.get("video")
        if video:
            Video.objects.create(
                aula=self.object,
                nome=video.name,
                video_url=video,
            )
        return response


class AulaExcluirView(DeleteView):
    model = Aula
    template_name = "conteudos/aula_excluir.html"
    success_url = reverse_lazy("conteudos:aula_listar_admin")
