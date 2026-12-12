"""Painéis (#11): o do produtor (`/produtor/`), o Resumo (#32), o Extrato e
a Agenda de recebíveis em `/recebimentos/`, e a base do painel do afiliado
(`afiliados.views.PainelView`). As consultas ficam em `financeiro.paineis`."""

import logging

from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import FormView
from django.views.generic import ListView
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from omiva.core.emails import agendar_email
from omiva.financeiro import exportar
from omiva.financeiro import paineis
from omiva.financeiro.forms import ATALHOS_DIAS
from omiva.financeiro.forms import ContestacaoForm
from omiva.financeiro.forms import PeriodoForm
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Lancamento
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.views import RecebimentosMixin
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import provedor_padrao
from omiva.usuarios.mixins import ProdutorRequeridoMixin

logger = logging.getLogger(__name__)


class PeriodoMixin:
    """Lê o período do GET (`financeiro.forms.PeriodoForm`) e o põe no
    contexto, com os atalhos para o template `financeiro/_periodo.html`."""

    def dispatch(self, request, *args, **kwargs):
        self.form_periodo = PeriodoForm(request.GET)
        self.periodo = self.form_periodo.periodo()
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "form_periodo": self.form_periodo,
                "periodo": self.periodo,
                "atalhos": ATALHOS_DIAS,
            }
        )
        return context


def dados_do_grafico(dias: list, series: list[dict], *, empilhado=False) -> dict:
    """Dados do `financeiro/js/grafico.js`: um rótulo por dia (cada item de
    `dias` tem `data`) e as séries. Cada série tem `rotulo`, `valores`,
    `tipo` ("bar" ou "line"), `eixo` ("y" ou "y1"), se for dinheiro,
    `moeda: true` e, opcional, `cor` ("marca", "destaque", "perigo" ou
    "perigo-escuro"). Com `empilhado`, as barras de um dia se empilham: as
    positivas acima de zero e as negativas abaixo."""
    return {
        "rotulos": [dia.data.strftime("%d/%m") for dia in dias],
        "series": series,
        "empilhado": empilhado,
    }


def _em_reais(centavos: int) -> float:
    return float(de_centavos(centavos))


# Produtor
# ------------------------------------------------------------------------------


class PainelProdutorView(ProdutorRequeridoMixin, PeriodoMixin, ListView):
    """Página inicial da área do produtor: vendas do período por produto e
    por dia, e a lista das vendas, com o comprador."""

    template_name = "financeiro/produtor/painel.html"
    context_object_name = "vendas"
    paginate_by = 50

    def get_queryset(self):
        return paineis.vendas_do_produtor(self.request.user, self.periodo)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        resumo = paineis.resumo_do_produtor(self.request.user, self.periodo)
        context.update(
            {
                "resumo": resumo,
                "saldo": paineis.saldo_do_papel(self.request.user, Papel.PRODUTOR),
                "grafico": dados_do_grafico(
                    resumo.dias,
                    [
                        {
                            "rotulo": "Faturamento (R$)",
                            "valores": [_em_reais(dia.centavos) for dia in resumo.dias],
                            "tipo": "bar",
                            "eixo": "y",
                            "moeda": True,
                        },
                        {
                            "rotulo": "Vendas",
                            "valores": [dia.vendas for dia in resumo.dias],
                            "tipo": "line",
                            "eixo": "y1",
                        },
                    ],
                ),
            }
        )
        return context


class VendasCsvView(ProdutorRequeridoMixin, PeriodoMixin, View):
    """As vendas do período em CSV, com as colunas da lista do painel. É o
    relatório que o produtor usa para emitir a nota fiscal (decisão de
    produto de 2026-11-25)."""

    def get(self, request, *args, **kwargs):
        vendas = paineis.vendas_do_produtor(request.user, self.periodo)
        cabecalho = [
            "Aprovado em",
            "Pedido",
            "Produto",
            "Comprador",
            "E-mail do comprador",
            "Meio",
            "Parcelas",
            "Valor (R$)",
            "Sua parte (R$)",
            "Afiliado",
            "Comissão do afiliado (R$)",
            "Reembolsado ou contestado (R$)",
            "Situação",
        ]
        linhas = (
            [
                exportar.data_hora(venda.aprovado_em),
                str(venda.pedido_id),
                exportar.texto(venda.produto_nome),
                exportar.texto(venda.pedido.comprador_nome),
                exportar.texto(venda.pedido.email_contato),
                venda.get_meio_display(),
                str(venda.parcelas),
                exportar.valor(venda.rateio.preco_centavos),
                exportar.valor(venda.rateio.produtor_centavos),
                exportar.texto(_nome_do_afiliado(venda.rateio.afiliado)),
                exportar.valor(venda.rateio.afiliado_centavos),
                exportar.valor(-venda.revertido_centavos),
                venda.get_status_display(),
            ]
            for venda in vendas.iterator()
        )
        return exportar.resposta_csv(
            _nome_do_arquivo("vendas", self.periodo), cabecalho, linhas
        )


def _nome_do_afiliado(afiliado) -> str:
    if afiliado is None:
        return ""
    return afiliado.nome_completo or afiliado.email


def _nome_do_arquivo(prefixo: str, periodo: paineis.Periodo) -> str:
    return f"{prefixo}-{periodo.inicio:%Y-%m-%d}-a-{periodo.fim:%Y-%m-%d}.csv"


# Recebimentos: Resumo, Extrato e Agenda (/recebimentos/)
# ------------------------------------------------------------------------------

ROTULO_DO_PAPEL = {Papel.PRODUTOR: "Como produtor", Papel.AFILIADO: "Como afiliado"}
COR_DO_PAPEL = {Papel.PRODUTOR: "marca", Papel.AFILIADO: "destaque"}
DESCONTOS = (
    (Lancamento.Tipo.ESTORNO, "Reembolsos", "perigo"),
    (Lancamento.Tipo.CHARGEBACK, "Contestações", "perigo-escuro"),
)


def _serie_de_barras(rotulo: str, dias: list, chave: str, cor: str) -> dict:
    return {
        "rotulo": rotulo,
        "valores": [_em_reais(dia.somas[chave]) for dia in dias],
        "tipo": "bar",
        "eixo": "y",
        "moeda": True,
        "cor": cor,
    }


def _series_dos_papeis(papeis: list[str], dias: list) -> list[dict]:
    return [
        _serie_de_barras(ROTULO_DO_PAPEL[papel], dias, papel, COR_DO_PAPEL[papel])
        for papel in papeis
    ]


class ResumoView(RecebimentosMixin, PeriodoMixin, TemplateView):
    """A aba inicial de /recebimentos/ (#32): cards por papel e no total,
    o gráfico do que entrou e foi descontado no período e o da agenda dos
    próximos dias. Cada papel aparece só para quem o tem
    (`paineis.papeis_do_usuario`)."""

    template_name = "financeiro/recebimentos.html"
    aba = "resumo"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        papeis = context["papeis"]
        movimento = paineis.movimento(usuario, self.periodo)
        agenda = paineis.agenda_por_papel(usuario)
        padrao = provedor_padrao()
        context.update(
            {
                "gateway_padrao": padrao,
                "conta_padrao": ContaRecebimento.objects.filter(
                    usuario=usuario, provedor=padrao
                ).first(),
                "cards": [
                    {
                        "rotulo": ROTULO_DO_PAPEL[papel],
                        "movimento": movimento.por_papel[papel],
                        "a_liberar_centavos": paineis.saldo_do_papel(
                            usuario, papel
                        ).a_liberar_centavos,
                    }
                    for papel in papeis
                ],
                "total": paineis.saldo_total(usuario),
                "grafico_movimento": dados_do_grafico(
                    movimento.dias,
                    _series_dos_papeis(papeis, movimento.dias)
                    + [
                        _serie_de_barras(rotulo, movimento.dias, tipo, cor)
                        for tipo, rotulo, cor in DESCONTOS
                    ],
                    empilhado=True,
                ),
                "grafico_agenda": dados_do_grafico(
                    agenda.dias,
                    _series_dos_papeis(papeis, agenda.dias),
                    empilhado=True,
                ),
                "agenda_depois_centavos": agenda.depois_centavos,
                "dias_da_agenda": paineis.DIAS_DO_GRAFICO_DA_AGENDA,
            }
        )
        return context


class ExtratoView(RecebimentosMixin, PeriodoMixin, ListView):
    """Uma linha por lançamento do livro-razão do usuário, criado no
    período."""

    template_name = "financeiro/extrato.html"
    aba = "extrato"
    context_object_name = "lancamentos"
    paginate_by = 50

    def get_queryset(self):
        return paineis.extrato(self.request.user, self.periodo)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["agora"] = timezone.now()
        return context


class ExtratoCsvView(RecebimentosMixin, PeriodoMixin, View):
    def get(self, request, *args, **kwargs):
        cabecalho = [
            "Data",
            "Tipo",
            "Produto",
            "Pedido",
            "Papel",
            "Parcela",
            "Valor (R$)",
            "Liberação",
        ]
        linhas = (
            [
                exportar.data_hora(lancamento.data_criacao),
                lancamento.get_tipo_display(),
                exportar.texto(lancamento.produto_nome),
                str(lancamento.pedido_pk or ""),
                lancamento.get_papel_display(),
                str(lancamento.parcela or ""),
                exportar.valor(lancamento.centavos),
                exportar.data_hora(lancamento.liberado_em),
            ]
            for lancamento in paineis.extrato(request.user, self.periodo).iterator()
        )
        return exportar.resposta_csv(
            _nome_do_arquivo("extrato", self.periodo), cabecalho, linhas
        )


class AgendaView(RecebimentosMixin, TemplateView):
    """Agenda de recebíveis: o que ainda vai ser liberado, por dia, com o
    detalhe de cada parcela. Os contratos sobre os recebíveis (cessões e
    gravames) dependem do gateway e ficam na #8."""

    template_name = "financeiro/agenda.html"
    aba = "agenda"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        dias = paineis.agenda(self.request.user)
        context.update(
            {"dias": dias, "total_centavos": sum(dia.centavos for dia in dias)}
        )
        return context


@method_decorator(
    ratelimit(key="user", rate="5/h", method="POST", block=True), name="post"
)
class ContestarView(RecebimentosMixin, FormView):
    """Contestação de um dia da agenda: vai por e-mail para o contato da
    plataforma, com o que a agenda tem naquele dia."""

    template_name = "financeiro/contestar.html"
    aba = "agenda"
    form_class = ContestacaoForm

    def get_initial(self):
        return {"data": self.request.GET.get("data")}

    def form_valid(self, form):
        from omiva.financeiro.tasks import enviar_email_contestacao

        dados = form.cleaned_data
        agendar_email(
            enviar_email_contestacao,
            self.request.user.pk,
            dados["data"].isoformat(),
            dados["motivo"],
        )
        logger.info(
            "Contestação da agenda do usuário #%s para %s.",
            self.request.user.pk,
            dados["data"],
        )
        messages.success(
            self.request,
            "Contestação enviada à equipe. Responderemos pelo seu e-mail.",
        )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("recebimentos:agenda")
