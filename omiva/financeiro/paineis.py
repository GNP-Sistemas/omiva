"""Consultas dos painéis (#11): vendas do produtor, comissões do afiliado,
cliques, extrato, agenda de recebíveis e os indicadores da equipe.

Só leitura. As do produtor e do afiliado são sempre filtradas pelo usuário
logado; as da equipe (no fim do arquivo) são da plataforma inteira. Os
valores vêm do rateio de cada venda e do livro-razão (`Lancamento`), em
centavos. Uma venda conta no dia da aprovação do pagamento
(`Pagamento.aprovado_em`), no fuso do site; estornada depois, continua no
dia em que entrou e aparece também em "reembolsos e contestações".
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta

from django.db.models import Count
from django.db.models import Exists
from django.db.models import F
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import QuerySet
from django.db.models import Subquery
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.db.models.functions import TruncDate
from django.utils import timezone

from omiva.financeiro.models import Lancamento
from omiva.financeiro.services import SaldoLivro
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.models import Pagamento
from omiva.vendas.models import PedidoItem

# Período livre mais longo que o painel aceita.
MAXIMO_DIAS = 366
PERIODO_PADRAO_DIAS = 30

TIPOS_REVERSAO = (Lancamento.Tipo.ESTORNO, Lancamento.Tipo.CHARGEBACK)


@dataclass(frozen=True)
class Periodo:
    """Dias de `inicio` a `fim`, os dois inclusive, no fuso do site."""

    inicio: date
    fim: date

    @classmethod
    def ultimos(cls, dias: int, hoje: date | None = None) -> Periodo:
        """Os últimos `dias` dias, hoje incluído."""
        hoje = hoje or timezone.localdate()
        return cls(hoje - timedelta(days=dias - 1), hoje)

    @property
    def desde(self) -> datetime:
        return timezone.make_aware(datetime.combine(self.inicio, time.min))

    @property
    def ate(self) -> datetime:
        """Início do dia seguinte ao `fim` (exclusivo)."""
        return timezone.make_aware(
            datetime.combine(self.fim + timedelta(days=1), time.min)
        )

    @property
    def dias(self) -> list[date]:
        return [
            self.inicio + timedelta(days=n)
            for n in range((self.fim - self.inicio).days + 1)
        ]

    def filtro(self, campo: str) -> Q:
        return Q(**{f"{campo}__gte": self.desde, f"{campo}__lt": self.ate})


# Anotações
# ------------------------------------------------------------------------------


def _itens_do_pedido(pedido: str):
    """O checkout é por produto (#7): o pedido tem um item, e o primeiro
    representa a venda."""
    return PedidoItem.objects.filter(pedido=OuterRef(pedido)).order_by("pk")


def _com_produto(qs: QuerySet, pedido: str = "pedido") -> QuerySet:
    itens = _itens_do_pedido(pedido)
    return qs.annotate(
        produto_pk=Subquery(itens.values("produto")[:1]),
        produto_nome=Subquery(itens.values("produto__nome")[:1]),
    )


def _revertido(papel: str):
    """Soma (negativa) dos estornos e contestações lançados contra a parte
    `papel` do pagamento."""
    debitos = (
        Lancamento.objects.filter(
            pagamento=OuterRef("pk"), papel=papel, tipo__in=TIPOS_REVERSAO
        )
        .order_by()
        .values("pagamento")
        .annotate(total=Sum("centavos"))
        .values("total")
    )
    return Coalesce(Subquery(debitos), 0)


# Produtor
# ------------------------------------------------------------------------------


def vendas_do_produtor(usuario, periodo: Periodo) -> QuerySet[Pagamento]:
    """Pagamentos aprovados no período cujo rateio tem o usuário como
    produtor, do mais recente ao mais antigo."""
    vendas = Pagamento.objects.filter(
        periodo.filtro("aprovado_em"), rateio__produtor=usuario
    ).select_related("rateio__afiliado", "pedido__usuario")
    return (
        _com_produto(vendas)
        .annotate(revertido_centavos=_revertido(Papel.PRODUTOR))
        .order_by("-aprovado_em", "-pk")
    )


@dataclass
class TotaisProdutor:
    vendas: int = 0
    faturamento_centavos: int = 0
    parte_centavos: int = 0
    revertidas: int = 0
    revertido_centavos: int = 0
    com_afiliado: int = 0
    comissoes_centavos: int = 0
    cliques: int = 0

    def somar_venda(self, venda: Pagamento) -> None:
        rateio = venda.rateio
        self.vendas += 1
        self.faturamento_centavos += rateio.preco_centavos
        self.parte_centavos += rateio.produtor_centavos
        if venda.revertido_centavos:
            self.revertidas += 1
            self.revertido_centavos -= venda.revertido_centavos
        if rateio.afiliado_id:
            self.com_afiliado += 1
            self.comissoes_centavos += rateio.afiliado_centavos

    def somar(self, outro: TotaisProdutor) -> None:
        for nome in self.__dataclass_fields__:
            setattr(self, nome, getattr(self, nome) + getattr(outro, nome))


@dataclass
class LinhaProduto:
    nome: str
    totais: TotaisProdutor = field(default_factory=TotaisProdutor)


@dataclass
class Dia:
    data: date
    vendas: int = 0
    centavos: int = 0
    cliques: int = 0


@dataclass
class ResumoProdutor:
    produtos: list[LinhaProduto]
    total: TotaisProdutor
    dias: list[Dia]


def _cliques_por_produto_e_dia(filtro: Q, periodo: Periodo):
    from omiva.afiliados.models import Clique

    cliques = (
        Clique.objects.filter(filtro, periodo.filtro("data_criacao"))
        .values_list("afiliacao__produto_id", "data_criacao")
        .order_by()
    )
    for produto_id, quando in cliques.iterator():
        yield produto_id, timezone.localdate(quando)


def resumo_do_produtor(usuario, periodo: Periodo) -> ResumoProdutor:
    """Totais por produto e por dia das vendas e dos cliques do período.
    Lista todos os produtos do produtor, mesmo os sem venda."""
    from omiva.conteudos.models import Produto

    linhas = {
        pk: LinhaProduto(nome)
        for pk, nome in Produto.objects.filter(produtor__usuario=usuario)
        .order_by("nome", "pk")
        .values_list("pk", "nome")
    }
    dias = {dia: Dia(dia) for dia in periodo.dias}
    for venda in vendas_do_produtor(usuario, periodo).iterator():
        linha = linhas.setdefault(venda.produto_pk, LinhaProduto(venda.produto_nome))
        linha.totais.somar_venda(venda)
        dia = dias[timezone.localdate(venda.aprovado_em)]
        dia.vendas += 1
        dia.centavos += venda.rateio.preco_centavos
    for produto_id, dia in _cliques_por_produto_e_dia(
        Q(afiliacao__produto__produtor__usuario=usuario), periodo
    ):
        if produto_id in linhas:
            linhas[produto_id].totais.cliques += 1
        dias[dia].cliques += 1

    total = TotaisProdutor()
    for linha in linhas.values():
        total.somar(linha.totais)
    return ResumoProdutor(list(linhas.values()), total, list(dias.values()))


# Afiliado
# ------------------------------------------------------------------------------


def comissoes_do_afiliado(usuario, periodo: Periodo) -> QuerySet[Pagamento]:
    """Pagamentos aprovados no período cujo rateio paga comissão ao
    usuário. Sem dados do comprador: o afiliado não os vê."""
    vendas = Pagamento.objects.filter(
        periodo.filtro("aprovado_em"), rateio__afiliado=usuario
    ).select_related("rateio")
    return (
        _com_produto(vendas)
        .annotate(revertido_centavos=_revertido(Papel.AFILIADO))
        .order_by("-aprovado_em", "-pk")
    )


@dataclass
class TotaisAfiliado:
    cliques: int = 0
    vendas: int = 0
    comissoes_centavos: int = 0
    revertido_centavos: int = 0

    def somar(self, outro: TotaisAfiliado) -> None:
        for nome in self.__dataclass_fields__:
            setattr(self, nome, getattr(self, nome) + getattr(outro, nome))


@dataclass
class LinhaAfiliado:
    nome: str
    totais: TotaisAfiliado = field(default_factory=TotaisAfiliado)


@dataclass
class ResumoAfiliado:
    produtos: list[LinhaAfiliado]
    total: TotaisAfiliado
    dias: list[Dia]


def resumo_do_afiliado(usuario, periodo: Periodo) -> ResumoAfiliado:
    """Cliques, vendas e comissões do período por produto e por dia, de
    todas as afiliações do usuário (inclusive as revogadas)."""
    from omiva.afiliados.models import Afiliacao

    linhas = {
        pk: LinhaAfiliado(nome)
        for pk, nome in Afiliacao.objects.filter(usuario=usuario)
        .order_by("produto__nome", "pk")
        .values_list("produto_id", "produto__nome")
    }
    dias = {dia: Dia(dia) for dia in periodo.dias}
    for venda in comissoes_do_afiliado(usuario, periodo).iterator():
        linha = linhas.setdefault(venda.produto_pk, LinhaAfiliado(venda.produto_nome))
        linha.totais.vendas += 1
        linha.totais.comissoes_centavos += venda.rateio.afiliado_centavos
        linha.totais.revertido_centavos -= venda.revertido_centavos
        dia = dias[timezone.localdate(venda.aprovado_em)]
        dia.vendas += 1
        dia.centavos += venda.rateio.afiliado_centavos
    for produto_id, dia in _cliques_por_produto_e_dia(
        Q(afiliacao__usuario=usuario), periodo
    ):
        if produto_id in linhas:
            linhas[produto_id].totais.cliques += 1
        dias[dia].cliques += 1

    total = TotaisAfiliado()
    for linha in linhas.values():
        total.somar(linha.totais)
    return ResumoAfiliado(list(linhas.values()), total, list(dias.values()))


# Saldo, extrato e agenda
# ------------------------------------------------------------------------------


def _saldo(lancamentos: QuerySet[Lancamento], agora: datetime | None) -> SaldoLivro:
    agora = agora or timezone.now()
    somas = lancamentos.aggregate(
        disponivel=Coalesce(Sum("centavos", filter=Q(liberado_em__lte=agora)), 0),
        a_liberar=Coalesce(Sum("centavos", filter=Q(liberado_em__gt=agora)), 0),
    )
    return SaldoLivro(somas["disponivel"], somas["a_liberar"])


def saldo_do_papel(usuario, papel: str, agora: datetime | None = None) -> SaldoLivro:
    """Disponível e a liberar do usuário num papel, somando todos os
    gateways (como `services.saldo`, que é por gateway). O saque sai do
    saldo todo, sem papel, então o disponível de um papel não o desconta:
    só o a liberar é exato por papel (#32)."""
    return _saldo(Lancamento.objects.filter(usuario=usuario, papel=papel), agora)


def saldo_total(usuario, agora: datetime | None = None) -> SaldoLivro:
    """Disponível e a liberar do usuário em todos os gateways, com os
    saques descontados."""
    return _saldo(Lancamento.objects.filter(usuario=usuario), agora)


def _lancamentos_do_usuario(usuario) -> QuerySet[Lancamento]:
    lancamentos = Lancamento.objects.filter(usuario=usuario).annotate(
        pedido_pk=F("pagamento__pedido_id")
    )
    return _com_produto(lancamentos, pedido="pagamento__pedido")


def extrato(usuario, periodo: Periodo) -> QuerySet[Lancamento]:
    """Os lançamentos do usuário criados no período, do mais recente ao mais
    antigo."""
    return (
        _lancamentos_do_usuario(usuario)
        .filter(periodo.filtro("data_criacao"))
        .order_by("-data_criacao", "-pk")
    )


@dataclass
class DiaAgenda:
    data: date
    centavos: int = 0
    lancamentos: list[Lancamento] = field(default_factory=list)


def agenda(usuario, agora: datetime | None = None) -> list[DiaAgenda]:
    """O que ainda vai ser liberado, por dia: os créditos de venda (um por
    parcela) e os débitos de estornos e contestações sobre eles, que saem
    na mesma data do crédito (financeiro.services._lancar_reversao)."""
    agora = agora or timezone.now()
    lancamentos = (
        _lancamentos_do_usuario(usuario)
        .filter(liberado_em__gt=agora)
        .order_by("liberado_em", "pk")
    )
    dias: dict[date, DiaAgenda] = {}
    for lancamento in lancamentos:
        data = timezone.localdate(lancamento.liberado_em)
        dia = dias.setdefault(data, DiaAgenda(data))
        dia.centavos += lancamento.centavos
        dia.lancamentos.append(lancamento)
    return list(dias.values())


def agenda_do_dia(usuario, data: date) -> DiaAgenda:
    """A agenda de um dia só (para o e-mail da contestação)."""
    for dia in agenda(usuario):
        if dia.data == data:
            return dia
    return DiaAgenda(data)


# Recebimentos (#32)
# ------------------------------------------------------------------------------

# Dias do gráfico da agenda na página de recebimentos, hoje incluído.
DIAS_DO_GRAFICO_DA_AGENDA = 30


def papeis_do_usuario(usuario) -> list[str]:
    """Os papéis que a página de recebimentos mostra: produtor para quem é
    produtor; afiliado para quem tem alguma afiliação (mesmo revogada) ou
    algum lançamento como afiliado, e para o recebedor que não é produtor
    (sem afiliação ainda, ele vê os números de afiliado zerados)."""
    from omiva.afiliados.models import Afiliacao

    produtor = usuario.eh_produtor
    afiliado = (
        not produtor
        or Afiliacao.objects.filter(usuario=usuario).exists()
        or Lancamento.objects.filter(usuario=usuario, papel=Papel.AFILIADO).exists()
    )
    return [
        papel
        for papel, mostra in ((Papel.PRODUTOR, produtor), (Papel.AFILIADO, afiliado))
        if mostra
    ]


@dataclass
class DiaSomas:
    """Somas de um dia, em centavos, por chave (um papel ou um tipo de
    lançamento)."""

    data: date
    somas: defaultdict[str, int] = field(default_factory=lambda: defaultdict(int))


@dataclass
class MovimentoDoPapel:
    entrou_centavos: int = 0
    descontos_centavos: int = 0


@dataclass
class Movimento:
    """O que entrou e o que foi descontado no período. Em cada dia, as
    somas das entradas ficam no papel (`Papel.PRODUTOR`, `Papel.AFILIADO`)
    e as dos descontos, no tipo (`Lancamento.Tipo.ESTORNO`,
    `Lancamento.Tipo.CHARGEBACK`)."""

    dias: list[DiaSomas]
    por_papel: defaultdict[str, MovimentoDoPapel]


def movimento(usuario, periodo: Periodo) -> Movimento:
    """Os créditos de venda (a parte do usuário) e os descontos de
    reembolsos e contestações lançados no período, por dia do lançamento,
    no fuso do site. Saques e taxas de saque ficam de fora: são o dinheiro
    do próprio usuário saindo do saldo, e não entram nem saem como venda."""
    dias = {dia: DiaSomas(dia) for dia in periodo.dias}
    por_papel: defaultdict[str, MovimentoDoPapel] = defaultdict(MovimentoDoPapel)
    linhas = (
        Lancamento.objects.filter(
            periodo.filtro("data_criacao"),
            usuario=usuario,
            tipo__in=(Lancamento.Tipo.VENDA, *TIPOS_REVERSAO),
        )
        .annotate(dia=TruncDate("data_criacao"))
        .values("dia", "papel", "tipo")
        .annotate(centavos=Sum("centavos"))
        .order_by()
    )
    for linha in linhas:
        dia, papel, centavos = dias[linha["dia"]], linha["papel"], linha["centavos"]
        if linha["tipo"] == Lancamento.Tipo.VENDA:
            dia.somas[papel] += centavos
            por_papel[papel].entrou_centavos += centavos
        else:
            dia.somas[linha["tipo"]] += centavos
            por_papel[papel].descontos_centavos += centavos
    return Movimento(list(dias.values()), por_papel)


@dataclass
class AgendaPorPapel:
    """O que vai ser liberado nos próximos dias, por dia e por papel, e o
    total que vem depois deles."""

    dias: list[DiaSomas]
    depois_centavos: int


def agenda_por_papel(
    usuario,
    dias: int = DIAS_DO_GRAFICO_DA_AGENDA,
    agora: datetime | None = None,
) -> AgendaPorPapel:
    """A agenda (`agenda`) dos próximos `dias` dias, hoje incluído, somada
    por dia e por papel, e o total a liberar depois deles."""
    agora = agora or timezone.now()
    hoje = timezone.localdate(agora)
    janela = Periodo(hoje, hoje + timedelta(days=dias - 1))
    a_liberar = Lancamento.objects.filter(usuario=usuario, liberado_em__gt=agora)
    por_dia = {dia: DiaSomas(dia) for dia in janela.dias}
    linhas = (
        a_liberar.filter(liberado_em__lt=janela.ate)
        .annotate(dia=TruncDate("liberado_em"))
        .values("dia", "papel")
        .annotate(centavos=Sum("centavos"))
        .order_by()
    )
    for linha in linhas:
        por_dia[linha["dia"]].somas[linha["papel"]] += linha["centavos"]
    depois = a_liberar.filter(liberado_em__gte=janela.ate).aggregate(
        total=Coalesce(Sum("centavos"), 0)
    )
    return AgendaPorPapel(list(por_dia.values()), depois["total"])


# Equipe
# ------------------------------------------------------------------------------


@dataclass
class IndicadoresPlataforma:
    """Números da plataforma num período, para o painel da equipe.

    Diferente dos painéis do produtor e do afiliado, os reembolsos e as
    contestações contam pelo dia em que o débito entrou no livro-razão (o
    que aconteceu hoje), e não pela coorte das vendas do período.
    """

    vendas: int = 0
    faturamento_centavos: int = 0
    receita_plataforma_centavos: int = 0
    revertidas: int = 0
    revertido_centavos: int = 0
    novos_usuarios: int = 0
    novos_produtores: int = 0


def indicadores_da_plataforma(periodo: Periodo) -> IndicadoresPlataforma:
    """Vendas aprovadas, faturamento (preço à vista), receita da plataforma
    (`Rateio.plataforma_centavos`: taxa, juros e sobra), reembolsos e
    contestações lançados, e cadastros novos no período."""
    from omiva.usuarios.models import Produtor
    from omiva.usuarios.models import Usuario

    vendas = Pagamento.objects.filter(
        periodo.filtro("aprovado_em"), rateio__isnull=False
    ).aggregate(
        quantas=Count("pk"),
        faturamento=Coalesce(Sum("rateio__preco_centavos"), 0),
        plataforma=Coalesce(Sum("rateio__plataforma_centavos"), 0),
    )
    revertidas = Pagamento.objects.filter(
        Exists(
            Lancamento.objects.filter(
                periodo.filtro("data_criacao"),
                pagamento=OuterRef("pk"),
                tipo__in=TIPOS_REVERSAO,
            )
        ),
        rateio__isnull=False,
    ).aggregate(quantas=Count("pk"), valor=Coalesce(Sum("rateio__preco_centavos"), 0))
    return IndicadoresPlataforma(
        vendas=vendas["quantas"],
        faturamento_centavos=vendas["faturamento"],
        receita_plataforma_centavos=vendas["plataforma"],
        revertidas=revertidas["quantas"],
        revertido_centavos=revertidas["valor"],
        novos_usuarios=Usuario.objects.filter(periodo.filtro("date_joined")).count(),
        novos_produtores=Produtor.objects.filter(
            periodo.filtro("data_criacao")
        ).count(),
    )


@dataclass(frozen=True)
class RepassesPendentes:
    quantos: int
    centavos: int


def repasses_pendentes() -> RepassesPendentes:
    """Saques pedidos que o gateway ainda não concluiu, agora."""
    from omiva.financeiro.models import Repasse
    from omiva.pagamentos.gateways import StatusRepasse

    totais = Repasse.objects.filter(status=StatusRepasse.PENDENTE).aggregate(
        quantos=Count("pk"), centavos=Coalesce(Sum("centavos"), 0)
    )
    return RepassesPendentes(totais["quantos"], totais["centavos"])
