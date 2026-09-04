from django.shortcuts import render
from django.views.generic import TemplateView

from gnp_lms.conteudos.models import Modulo

class HomePageView(TemplateView):
    template_name = "paginas/home.html"
    get_context_data = lambda self, **kwargs: {
        "titulo": "Página Inicial", 
        "modulos_em_alta": Modulo.objects.filter(em_alta=True),
        "modulos_em_promocao": Modulo.objects.filter()
        }
