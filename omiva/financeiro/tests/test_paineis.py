from __future__ import annotations

from datetime import date
from datetime import datetime
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from omiva.afiliados.models import Afiliacao
from omiva.afiliados.models import Clique
from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.financeiro import paineis
from omiva.financeiro import services
from omiva.financeiro.models import Lancamento
from omiva.financeiro.models import Repasse
from omiva.financeiro.paineis import Periodo
from omiva.financeiro.tests.factories import vender
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.models import Usuario
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.tests.factories import PedidoComItemFactory

pytestmark = pytest.mark.django_db

SP = ZoneInfo("America/Sao_Paulo")
HOJE = timezone.localdate()


def _em(dia: date, hora: int = 12, minuto: int = 0) -> datetime:
    return datetime(dia.year, dia.month, dia.day, hora, minuto, tzinfo=SP)


def _clique(afiliacao, quando):
    clique = Clique.objects.create(afiliacao=afiliacao)
    Clique.objects.filter(pk=clique.pk).update(data_criacao=quando)
    return clique


def _produtor():
    return ProdutorFactory().usuario


class TestPeriodo:
    def test_ultimos_dias_incluem_hoje(self):
        periodo = Periodo.ultimos(7, hoje=date(2026, 12, 8))

        assert periodo == Periodo(date(2026, 12, 2), date(2026, 12, 8))
        assert len(periodo.dias) == 7
        assert periodo.dias[0] == date(2026, 12, 2)
        assert periodo.dias[-1] == date(2026, 12, 8)

    def test_limites_no_fuso_do_site(self):
        periodo = Periodo(date(2026, 12, 1), date(2026, 12, 8))

        assert periodo.desde == datetime(2026, 12, 1, tzinfo=SP)
        assert periodo.ate == datetime(2026, 12, 9, tzinfo=SP)


class TestVendasDoProdutor:
    def test_so_as_vendas_aprovadas_do_produtor(self):
        produto = ProdutoFactory()
        minha = vender(produto)
        vender(ProdutoFactory())
        PagamentoFactory(pedido=PedidoComItemFactory(item=produto))

        vendas = paineis.vendas_do_produtor(
            produto.produtor.usuario, Periodo.ultimos(30)
        )

        assert list(vendas) == [minha]
        assert vendas[0].produto_nome == produto.nome
        assert vendas[0].revertido_centavos == 0

    def test_conta_pelo_dia_da_aprovacao_no_fuso_do_site(self):
        """23h30 em São Paulo já é o dia seguinte em UTC, e a venda continua
        no dia dela."""
        produto = ProdutoFactory()
        dia = HOJE - timedelta(days=3)
        dentro = vender(produto, aprovado_em=_em(dia, 23, 30))
        vender(produto, aprovado_em=_em(dia + timedelta(days=1), 0, 10))
        vender(produto, aprovado_em=_em(dia - timedelta(days=1), 23, 59))

        vendas = paineis.vendas_do_produtor(produto.produtor.usuario, Periodo(dia, dia))

        assert list(vendas) == [dentro]

    def test_aprovacao_antiga_de_pedido_recente_fica_fora(self):
        produto = ProdutoFactory()
        vender(produto, aprovado_em=_em(HOJE - timedelta(days=40)))

        assert not paineis.vendas_do_produtor(
            produto.produtor.usuario, Periodo.ultimos(30)
        ).exists()


class TestResumoDoProdutor:
    def test_totais_por_produto_batem_com_o_livro_razao(self):
        afiliacao = AfiliacaoFactory()
        curso = afiliacao.produto
        produtor = curso.produtor.usuario
        ebook = ProdutoFactory(produtor=curso.produtor, nome="E-book")
        sem_vendas = ProdutoFactory(produtor=curso.produtor, nome="Zero vendas")
        direta = vender(curso)
        com_afiliado = vender(curso, afiliacao=afiliacao)
        reembolsada = vender(ebook, preco="50.00")
        services.registrar_estorno_total(reembolsada)
        _clique(afiliacao, timezone.now())
        _clique(afiliacao, timezone.now() - timedelta(days=60))

        resumo = paineis.resumo_do_produtor(produtor, Periodo.ultimos(30))

        linhas = {linha.nome: linha.totais for linha in resumo.produtos}
        assert set(linhas) == {curso.nome, "E-book", sem_vendas.nome}
        assert linhas[curso.nome].vendas == 2
        assert linhas[curso.nome].faturamento_centavos == 20000
        assert linhas[curso.nome].parte_centavos == (
            direta.rateio.produtor_centavos + com_afiliado.rateio.produtor_centavos
        )
        assert linhas[curso.nome].com_afiliado == 1
        assert (
            linhas[curso.nome].comissoes_centavos
            == com_afiliado.rateio.afiliado_centavos
            > 0
        )
        assert linhas[curso.nome].cliques == 1
        assert linhas["E-book"].revertidas == 1
        assert (
            linhas["E-book"].revertido_centavos == reembolsada.rateio.produtor_centavos
        )
        assert linhas[sem_vendas.nome].vendas == 0
        creditos = sum(
            Lancamento.objects.filter(
                usuario=produtor, papel=Papel.PRODUTOR, tipo=Lancamento.Tipo.VENDA
            ).values_list("centavos", flat=True)
        )
        assert resumo.total.parte_centavos == creditos
        assert resumo.total.vendas == 3

    def test_por_dia(self):
        produto = ProdutoFactory()
        ontem = HOJE - timedelta(days=1)
        vender(produto, aprovado_em=_em(ontem))
        vender(produto, aprovado_em=_em(ontem, 18))

        resumo = paineis.resumo_do_produtor(
            produto.produtor.usuario, Periodo.ultimos(7)
        )

        assert [dia.data for dia in resumo.dias] == Periodo.ultimos(7).dias
        por_dia = {dia.data: dia for dia in resumo.dias}
        assert por_dia[ontem].vendas == 2
        assert por_dia[ontem].centavos == 20000
        assert por_dia[HOJE].vendas == 0

    def test_nao_mostra_cliques_nem_vendas_de_outro_produtor(self):
        afiliacao = AfiliacaoFactory()
        vender(afiliacao.produto, afiliacao=afiliacao)
        _clique(afiliacao, timezone.now())

        resumo = paineis.resumo_do_produtor(_produtor(), Periodo.ultimos(30))

        assert resumo.produtos == []
        assert resumo.total.vendas == resumo.total.cliques == 0


class TestResumoDoAfiliado:
    def test_comissoes_estornos_e_cliques(self):
        afiliacao = AfiliacaoFactory()
        afiliado = afiliacao.usuario
        venda = vender(afiliacao.produto, afiliacao=afiliacao)
        contestada = vender(afiliacao.produto, afiliacao=afiliacao)
        services.lancar_chargeback(contestada)
        vender(afiliacao.produto)
        _clique(afiliacao, timezone.now())
        _clique(afiliacao, timezone.now())

        resumo = paineis.resumo_do_afiliado(afiliado, Periodo.ultimos(30))

        [linha] = resumo.produtos
        assert linha.nome == afiliacao.produto.nome
        assert linha.totais.vendas == 2
        assert linha.totais.cliques == 2
        assert linha.totais.comissoes_centavos == (
            venda.rateio.afiliado_centavos + contestada.rateio.afiliado_centavos
        )
        assert linha.totais.revertido_centavos == contestada.rateio.afiliado_centavos
        assert sum(dia.cliques for dia in resumo.dias) == 2

    def test_so_as_comissoes_do_afiliado(self):
        afiliacao = AfiliacaoFactory()
        outra = AfiliacaoFactory(produto=afiliacao.produto)
        vender(afiliacao.produto, afiliacao=outra)

        vendas = paineis.comissoes_do_afiliado(afiliacao.usuario, Periodo.ultimos(30))

        assert not vendas.exists()


class TestSaldoDoPapel:
    def test_bate_com_o_saldo_do_livro_razao(self):
        afiliacao = AfiliacaoFactory()
        venda = vender(afiliacao.produto, afiliacao=afiliacao)
        afiliado = afiliacao.usuario

        assert paineis.saldo_do_papel(afiliado, Papel.AFILIADO) == services.saldo(
            afiliado, venda.provedor, papel=Papel.AFILIADO
        )
        assert (
            paineis.saldo_do_papel(afiliado, Papel.AFILIADO).a_liberar_centavos
            == venda.rateio.afiliado_centavos
        )


class TestExtrato:
    def test_lancamentos_do_usuario_no_periodo(self):
        produto = ProdutoFactory()
        produtor = produto.produtor.usuario
        venda = vender(produto)
        vender(ProdutoFactory())
        antiga = vender(produto)
        Lancamento.objects.filter(pagamento=antiga).update(
            data_criacao=timezone.now() - timedelta(days=60)
        )

        lancamentos = list(paineis.extrato(produtor, Periodo.ultimos(30)))

        assert [lancamento.pagamento for lancamento in lancamentos] == [venda]
        assert lancamentos[0].produto_nome == produto.nome
        assert lancamentos[0].pedido_pk == venda.pedido_id
        assert lancamentos[0].usuario == produtor


class TestAgenda:
    def test_creditos_futuros_por_dia_e_parcela(self):
        produto = ProdutoFactory()
        produtor = produto.produtor.usuario
        venda = vender(produto, meio="cartao", parcelas=2)

        dias = paineis.agenda(produtor)

        creditos = Lancamento.objects.filter(pagamento=venda, usuario=produtor)
        assert len(dias) == len({timezone.localdate(c.liberado_em) for c in creditos})
        assert sum(dia.centavos for dia in dias) == venda.rateio.produtor_centavos
        assert all(dia.data > HOJE for dia in dias)
        assert [d.data for d in dias] == sorted(d.data for d in dias)

    def test_estorno_abate_no_mesmo_dia(self):
        produto = ProdutoFactory()
        produtor = produto.produtor.usuario
        mantida = vender(produto)
        services.registrar_estorno_total(vender(produto))

        dias = paineis.agenda(produtor)

        assert sum(dia.centavos for dia in dias) == mantida.rateio.produtor_centavos
        tipos = {lanc.tipo for dia in dias for lanc in dia.lancamentos}
        assert tipos == {Lancamento.Tipo.VENDA, Lancamento.Tipo.ESTORNO}

    def test_liberado_fica_fora(self):
        produto = ProdutoFactory()
        venda = vender(produto)
        Lancamento.objects.filter(pagamento=venda).update(
            liberado_em=timezone.now() - timedelta(days=1)
        )

        assert paineis.agenda(produto.produtor.usuario) == []

    def test_agenda_do_dia(self):
        produto = ProdutoFactory()
        vender(produto)
        [dia] = paineis.agenda(produto.produtor.usuario)

        assert paineis.agenda_do_dia(produto.produtor.usuario, dia.data) == dia
        vazio = paineis.agenda_do_dia(produto.produtor.usuario, HOJE)
        assert vazio.centavos == 0
        assert vazio.lancamentos == []


def _lancar(usuario, chave, centavos, *, papel=Papel.PRODUTOR, tipo=None, **campos):
    campos.setdefault("liberado_em", timezone.now() + timedelta(days=10))
    lancamento = Lancamento.objects.create(
        provedor="falso",
        usuario=usuario,
        papel=papel,
        tipo=tipo or Lancamento.Tipo.VENDA,
        centavos=centavos,
        chave=chave,
        liberado_em=campos.pop("liberado_em"),
    )
    if campos:
        Lancamento.objects.filter(pk=lancamento.pk).update(**campos)
    return lancamento


class TestPapeisDoUsuario:
    def test_produtor_sem_afiliacao_so_produtor(self):
        assert paineis.papeis_do_usuario(_produtor()) == [Papel.PRODUTOR]

    def test_produtor_com_afiliacao_revogada_tem_os_dois(self):
        afiliacao = AfiliacaoFactory(status=Afiliacao.Status.REVOGADA)
        ProdutorFactory(usuario=afiliacao.usuario, conta_recebimento=False)

        assert paineis.papeis_do_usuario(afiliacao.usuario) == [
            Papel.PRODUTOR,
            Papel.AFILIADO,
        ]

    def test_produtor_com_lancamento_de_afiliado_tem_os_dois(self):
        produtor = _produtor()
        _lancar(produtor, "a", 100, papel=Papel.AFILIADO)

        assert paineis.papeis_do_usuario(produtor) == [Papel.PRODUTOR, Papel.AFILIADO]

    def test_quem_nao_e_produtor_e_afiliado(self):
        assert paineis.papeis_do_usuario(UsuarioFactory()) == [Papel.AFILIADO]


class TestSaldoTotal:
    def test_soma_os_gateways_e_desconta_os_saques(self):
        usuario = _produtor()
        ontem = timezone.now() - timedelta(days=1)
        _lancar(usuario, "a", 5000, liberado_em=ontem)
        _lancar(usuario, "b", 2000, papel=Papel.AFILIADO, liberado_em=ontem)
        _lancar(usuario, "c", 700)
        Lancamento.objects.create(
            provedor="outro",
            usuario=usuario,
            papel=Papel.PRODUTOR,
            tipo=Lancamento.Tipo.VENDA,
            centavos=300,
            liberado_em=ontem,
            chave="d",
        )
        _lancar(
            usuario,
            "e",
            -1500,
            papel="",
            tipo=Lancamento.Tipo.REPASSE,
            liberado_em=ontem,
        )
        _lancar(UsuarioFactory(), "f", 9999, liberado_em=ontem)

        saldo = paineis.saldo_total(usuario)

        assert saldo.disponivel_centavos == 5000 + 2000 + 300 - 1500
        assert saldo.a_liberar_centavos == 700
        assert saldo.disponivel_centavos == (
            services.saldo(usuario, "falso").disponivel_centavos
            + services.saldo(usuario, "outro").disponivel_centavos
        )


class TestMovimento:
    def test_entradas_por_papel_e_descontos_por_tipo_no_dia(self):
        usuario = _produtor()
        ontem = HOJE - timedelta(days=1)
        _lancar(usuario, "a", 8000, data_criacao=_em(ontem, 9))
        _lancar(usuario, "b", 2000, data_criacao=_em(ontem, 18))
        _lancar(usuario, "c", 500, papel=Papel.AFILIADO, data_criacao=_em(HOJE, 0, 30))
        _lancar(
            usuario, "d", -3000, tipo=Lancamento.Tipo.ESTORNO, data_criacao=_em(HOJE)
        )
        _lancar(
            usuario,
            "e",
            -200,
            papel=Papel.AFILIADO,
            tipo=Lancamento.Tipo.CHARGEBACK,
            data_criacao=_em(HOJE),
        )

        movimento = paineis.movimento(usuario, Periodo.ultimos(7))

        assert len(movimento.dias) == 7
        dia_de_ontem, dia_de_hoje = movimento.dias[-2], movimento.dias[-1]
        assert dia_de_ontem.somas == {Papel.PRODUTOR: 10000}
        assert dia_de_hoje.somas == {
            Papel.AFILIADO: 500,
            Lancamento.Tipo.ESTORNO: -3000,
            Lancamento.Tipo.CHARGEBACK: -200,
        }
        produtor = movimento.por_papel[Papel.PRODUTOR]
        assert (produtor.entrou_centavos, produtor.descontos_centavos) == (10000, -3000)
        afiliado = movimento.por_papel[Papel.AFILIADO]
        assert (afiliado.entrou_centavos, afiliado.descontos_centavos) == (500, -200)

    def test_saques_fora_do_periodo_e_de_outro_usuario_ficam_fora(self):
        usuario = _produtor()
        _lancar(usuario, "a", -1000, papel="", tipo=Lancamento.Tipo.REPASSE)
        _lancar(usuario, "b", -367, papel="", tipo=Lancamento.Tipo.TAXA_REPASSE)
        _lancar(usuario, "c", 4000, data_criacao=_em(HOJE - timedelta(days=8)))
        _lancar(UsuarioFactory(), "d", 4000)

        movimento = paineis.movimento(usuario, Periodo.ultimos(7))

        assert all(not dia.somas for dia in movimento.dias)
        assert movimento.por_papel[Papel.PRODUTOR].entrou_centavos == 0

    def test_venda_de_verdade_bate_com_o_rateio(self):
        afiliacao = AfiliacaoFactory()
        venda = vender(afiliacao.produto, afiliacao=afiliacao)
        services.registrar_estorno_total(venda)

        movimento = paineis.movimento(afiliacao.usuario, Periodo.ultimos(7))

        afiliado = movimento.por_papel[Papel.AFILIADO]
        assert afiliado.entrou_centavos == venda.rateio.afiliado_centavos
        assert afiliado.descontos_centavos == -venda.rateio.afiliado_centavos


class TestAgendaPorPapel:
    def test_proximos_dias_por_papel_e_o_que_vem_depois(self):
        usuario = _produtor()
        agora = _em(HOJE, 12)
        amanha = HOJE + timedelta(days=1)
        _lancar(usuario, "a", 1000, liberado_em=_em(amanha, 8))
        _lancar(usuario, "b", 300, papel=Papel.AFILIADO, liberado_em=_em(amanha, 20))
        _lancar(
            usuario, "c", -100, tipo=Lancamento.Tipo.ESTORNO, liberado_em=_em(amanha, 8)
        )
        _lancar(usuario, "d", 50, liberado_em=_em(HOJE, 18))
        _lancar(usuario, "e", 70, liberado_em=_em(HOJE, 6))
        _lancar(usuario, "f", 2000, liberado_em=_em(HOJE + timedelta(days=29), 23))
        _lancar(usuario, "g", 4000, liberado_em=_em(HOJE + timedelta(days=30), 0, 1))
        _lancar(UsuarioFactory(), "h", 5000, liberado_em=_em(amanha))

        agenda = paineis.agenda_por_papel(usuario, agora=agora)

        assert [dia.data for dia in agenda.dias] == [
            HOJE + timedelta(days=n) for n in range(30)
        ]
        assert agenda.dias[0].somas == {Papel.PRODUTOR: 50}
        assert agenda.dias[1].somas == {Papel.PRODUTOR: 900, Papel.AFILIADO: 300}
        assert agenda.dias[29].somas == {Papel.PRODUTOR: 2000}
        assert agenda.depois_centavos == 4000
        total = sum(sum(dia.somas.values()) for dia in agenda.dias)
        assert total + agenda.depois_centavos == sum(
            dia.centavos for dia in paineis.agenda(usuario, agora=agora)
        )


class TestIndicadoresDaPlataforma:
    def test_vendas_faturamento_e_receita_batem_com_o_rateio(self):
        produto = ProdutoFactory()
        hoje = vender(produto, preco="100.00")
        outra = vender(produto, preco="50.00")
        vender(produto, preco="70.00", aprovado_em=_em(HOJE - timedelta(days=40)))

        numeros = paineis.indicadores_da_plataforma(Periodo(HOJE, HOJE))

        assert numeros.vendas == 2
        assert numeros.faturamento_centavos == 15000
        assert numeros.receita_plataforma_centavos == (
            hoje.rateio.plataforma_centavos + outra.rateio.plataforma_centavos
        )

    def test_reembolso_conta_no_dia_do_debito(self):
        """Uma venda antiga estornada hoje entra nos reembolsos de hoje,
        e não nas vendas de hoje."""
        antiga = vender(
            ProdutoFactory(), preco="80.00", aprovado_em=_em(HOJE - timedelta(days=3))
        )
        services.registrar_estorno_total(antiga)

        hoje = paineis.indicadores_da_plataforma(Periodo(HOJE, HOJE))
        ontem = paineis.indicadores_da_plataforma(
            Periodo(HOJE - timedelta(days=1), HOJE - timedelta(days=1))
        )

        assert hoje.vendas == 0
        assert hoje.revertidas == 1
        assert hoje.revertido_centavos == 8000
        assert ontem.revertidas == 0

    def test_cadastros_novos(self):
        UsuarioFactory()
        ProdutorFactory()
        Usuario.objects.filter(pk=UsuarioFactory().pk).update(
            date_joined=_em(HOJE - timedelta(days=40))
        )

        numeros = paineis.indicadores_da_plataforma(Periodo(HOJE, HOJE))

        assert numeros.novos_usuarios == 2
        assert numeros.novos_produtores == 1

    def test_repasses_pendentes(self):
        usuario = _produtor()
        for chave, status in (("a", "pendente"), ("b", "pendente"), ("c", "concluido")):
            Repasse.objects.create(
                usuario=usuario,
                provedor="falso",
                centavos=1000,
                status=status,
                chave=chave,
            )

        assert paineis.repasses_pendentes() == paineis.RepassesPendentes(2, 2000)
