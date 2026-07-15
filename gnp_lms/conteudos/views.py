from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView

from gnp_lms.conteudos.forms import ModuloForm
from gnp_lms.conteudos.models import Modulo


class ModuloListView(ListView):
    model = Modulo
    template_name = "conteudos/modulo_list.html"
    context_object_name = "modulos"


class ModuloDetailView(DetailView):
    model = Modulo
    template_name = "conteudos/modulo_detail.html"
    context_object_name = "modulo"


class ModuloCreateView(CreateView):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_list")


class ModuloUpdateView(UpdateView):
    model = Modulo
    template_name = "conteudos/modulo_form.html"
    form_class = ModuloForm
    success_url = reverse_lazy("conteudos:modulo_list")


class ModuloDeleteView(DeleteView):
    model = Modulo
    template_name = "conteudos/modulo_confirm_delete.html"
    success_url = reverse_lazy("conteudos:modulo_list")
