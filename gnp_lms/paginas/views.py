from django.db.models import Q
from django.utils import timezone
from django.views.generic import TemplateView

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote


class HomePageView(TemplateView):
    template_name = "paginas/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        agora = timezone.now()
        promocao_vigente = (
            Q(vendas_promocaoitem_modulo__promocao__ativo=True)
            & (
                Q(vendas_promocaoitem_modulo__promocao__data_inicio__isnull=True)
                | Q(vendas_promocaoitem_modulo__promocao__data_inicio__lte=agora)
            )
            & (
                Q(vendas_promocaoitem_modulo__promocao__data_fim__isnull=True)
                | Q(vendas_promocaoitem_modulo__promocao__data_fim__gte=agora)
            )
        )
        context.update(
            {
                "titulo": "Página Inicial",
                "modulos_em_alta": Modulo.objects.a_venda().filter(em_alta=True),
                "modulos_em_promocao": Modulo.objects.a_venda()
                .filter(promocao_vigente)
                .distinct()
                .prefetch_related("vendas_promocaoitem_modulo__promocao"),
                "arquivos_disponiveis": Arquivo.objects.a_venda().prefetch_related(
                    "vendas_promocaoitem_arquivo__promocao"
                ),
                "pacotes_disponiveis": Pacote.objects.a_venda()
                .order_by("nome")
                .prefetch_related(
                    "modulos", "arquivos", "vendas_promocaoitem_pacote__promocao"
                ),
            }
        )
        return context
