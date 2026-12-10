from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from unittest.mock import patch

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro import services
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import DivergenciaSaldo
from omiva.financeiro.models import Lancamento
from omiva.financeiro.models import Repasse
from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.tasks import conferir_saldos
from omiva.financeiro.tasks import criar_contas_do_gateway
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import EstornoInformado
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import Recebedor
from omiva.pagamentos.gateways import Saldo
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import StatusRepasse
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.services import aplicar_status
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.models import PedidoItem
from omiva.vendas.tests.factories import PedidoComItemFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


def _venda(*, preco="100.00", parcelas=1, meio="pix"):
    """Pagamento PENDENTE com o rateio que o checkout gravaria."""
    pedido = PedidoComItemFactory(preco=Decimal(preco))
    calculo = services.calcular_para_pedido(pedido, parcelas=parcelas)
    pagamento = PagamentoFactory(
        pedido=pedido,
        valor=de_centavos(calculo.total_centavos),
        meio=meio,
        parcelas=parcelas,
        rateio=False,
    )
    services.registrar_rateio(pagamento, calculo, services.produtor_do_pedido(pedido))
    return pagamento


def _aplicar(pagamento, status):
    with transaction.atomic():
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento.pk)
        aplicar_status(pagamento, status, origem=PagamentoEvento.Origem.WEBHOOK)
    return pagamento


def _creditos(pagamento):
    return {
        (lanc.papel, lanc.parcela): lanc.centavos
        for lanc in pagamento.lancamentos.filter(tipo=Lancamento.Tipo.VENDA)
    }


class TestProdutorDoPedido:
    def test_itens_de_um_produtor(self):
        pedido = PedidoComItemFactory()

        assert (
            services.produtor_do_pedido(pedido)
            == pedido.itens.get().produto.produtor.usuario
        )

    def test_itens_de_dois_produtores_sao_recusados(self):
        pedido = PedidoComItemFactory()
        PedidoItem.objects.create(pedido=pedido, produto=ProdutoFactory(), preco=1)

        with pytest.raises(RateioInvalido):
            services.produtor_do_pedido(pedido)


class TestPartesParaGateway:
    def test_plataforma_paga_as_taxas_e_o_produtor_vai_pela_conta(self):
        pagamento = _venda()

        partes = services.partes_para_gateway(pagamento.rateio)

        conta = ContaRecebimento.objects.get(usuario=pagamento.rateio.produtor)
        assert [
            (p.papel, p.id_recebedor, p.centavos, p.paga_taxas) for p in partes
        ] == [
            ("plataforma", "", 1189, True),
            ("produtor", conta.id_externo, 8811, False),
        ]

    def test_produtor_sem_conta_no_gateway(self):
        pagamento = _venda()
        ContaRecebimento.objects.all().delete()

        with pytest.raises(services.ContaAusente):
            services.partes_para_gateway(pagamento.rateio)


class TestLancarVenda:
    def test_aprovacao_credita_cada_parte_ate_o_fim_da_garantia(self):
        pagamento = _venda()
        antes = timezone.now()

        pagamento = _aplicar(pagamento, Status.APROVADO)

        assert _creditos(pagamento) == {("plataforma", 1): 1189, ("produtor", 1): 8811}
        credito = pagamento.lancamentos.get(papel=Papel.PRODUTOR)
        # Pix liquida na hora: vale a garantia de 7 dias.
        assert credito.liberado_em - antes >= timedelta(days=7)
        assert credito.liberado_em - antes < timedelta(days=7, minutes=1)
        assert credito.usuario == pagamento.rateio.produtor
        assert credito.provedor == "falso"

    @pytest.mark.parametrize("dias", [7, 15, 30])
    def test_garantia_vem_do_pedido(self, dias):
        pagamento = _venda()
        pagamento.pedido.garantia_dias = dias
        pagamento.pedido.save()
        aprovado_em = timezone.now()
        pagamento.registrar_aprovacao(aprovado_em)

        services.lancar_venda(pagamento, GatewayFalso())

        credito = pagamento.lancamentos.get(papel=Papel.PRODUTOR)
        assert pagamento.garantia_ate == aprovado_em + timedelta(days=dias)
        assert credito.liberado_em == pagamento.garantia_ate

    def test_aprovacao_grava_o_fim_da_garantia_e_a_disputa_ganha_nao_recomeca(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)
        pagamento.refresh_from_db()
        aprovado_em = pagamento.aprovado_em
        assert pagamento.garantia_ate == aprovado_em + timedelta(days=7)

        pagamento = _aplicar(pagamento, Status.EM_DISPUTA)
        pagamento = _aplicar(pagamento, Status.APROVADO)

        pagamento.refresh_from_db()
        assert pagamento.aprovado_em == aprovado_em

    def test_cartao_credita_uma_vez_por_parcela_na_liquidacao(self):
        pagamento = _venda(parcelas=3, meio="cartao")
        aprovado_em = timezone.now()
        pagamento.registrar_aprovacao(aprovado_em)

        services.lancar_venda(pagamento, GatewayFalso())

        creditos = list(
            pagamento.lancamentos.filter(papel=Papel.PRODUTOR).order_by("parcela")
        )
        assert [c.centavos for c in creditos] == [2937, 2937, 2937]
        # O GatewayFalso liquida a parcela N em N x 30 dias: depois da garantia.
        assert [c.liberado_em for c in creditos] == [
            aprovado_em + timedelta(days=30 * n) for n in (1, 2, 3)
        ]
        assert (
            sum(lanc.centavos for lanc in pagamento.lancamentos.all())
            == pagamento.rateio.total_centavos
        )

    def test_e_idempotente(self):
        pagamento = _venda()
        gateway = GatewayFalso()

        assert services.lancar_venda(pagamento, gateway) == 2
        assert services.lancar_venda(pagamento, gateway) == 0
        assert pagamento.lancamentos.count() == 2

    def test_pagamento_sem_rateio_nao_lanca(self, caplog):
        pagamento = PagamentoFactory(rateio=False)

        assert services.lancar_venda(pagamento, GatewayFalso()) == 0
        assert "sem rateio" in caplog.text

    def test_disputa_ganha_nao_credita_de_novo(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)
        pagamento = _aplicar(pagamento, Status.EM_DISPUTA)
        pagamento = _aplicar(pagamento, Status.APROVADO)

        assert pagamento.lancamentos.count() == 2


class TestEstorno:
    def test_parcial_debita_na_proporcao_e_mantem_aprovado(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)

        estorno = services.registrar_estorno(pagamento, EstornoInformado("re_1", 5000))

        assert estorno.centavos == 5000
        assert not estorno.total
        debitos = {
            lanc.papel: lanc.centavos
            for lanc in pagamento.lancamentos.filter(tipo=Lancamento.Tipo.ESTORNO)
        }
        # 50% de cada parte; o centavo do arredondamento sai da plataforma.
        assert debitos == {"produtor": -4405, "plataforma": -595}
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    def test_mesmo_estorno_reentregue_nao_debita_de_novo(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)

        services.registrar_estorno(pagamento, EstornoInformado("re_1", 5000))
        services.registrar_estorno(pagamento, EstornoInformado("re_1", 5000))

        assert pagamento.estornos.count() == 1
        assert pagamento.lancamentos.filter(tipo=Lancamento.Tipo.ESTORNO).count() == 2

    def test_estorno_acima_do_que_resta_e_limitado(self, caplog):
        pagamento = _aplicar(_venda(), Status.APROVADO)

        estorno = services.registrar_estorno(pagamento, EstornoInformado("re_1", 99999))

        assert estorno.centavos == 10000
        assert "mais do que resta" in caplog.text

    def test_total_depois_de_parcial_debita_so_o_que_falta(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)
        services.registrar_estorno(pagamento, EstornoInformado("re_1", 3000))

        pagamento = _aplicar(pagamento, Status.ESTORNADO)

        total = pagamento.estornos.get(total=True)
        assert total.centavos == 7000
        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 0
        assert services.saldo(pagamento.rateio.produtor, "falso").total_centavos == 0

    def test_estornado_sem_parcial_debita_tudo(self):
        pagamento = _aplicar(_aplicar(_venda(), Status.APROVADO), Status.ESTORNADO)

        assert pagamento.estornos.get().centavos == 10000
        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 0

    def test_debito_de_credito_a_liberar_sai_do_a_liberar(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)
        credito = pagamento.lancamentos.get(papel=Papel.PRODUTOR)

        services.registrar_estorno(pagamento, EstornoInformado("re_1", 10000))

        debito = credito.debitos.get()
        assert debito.liberado_em == credito.liberado_em


class TestChargeback:
    def test_debita_o_que_resta_de_cada_parte(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)
        services.registrar_estorno(pagamento, EstornoInformado("re_1", 2000))

        pagamento = _aplicar(pagamento, Status.CHARGEBACK)

        assert sum(lanc.centavos for lanc in pagamento.lancamentos.all()) == 0
        assert (
            pagamento.lancamentos.filter(tipo=Lancamento.Tipo.CHARGEBACK).count() == 2
        )

    def test_credito_ja_liberado_deixa_o_saldo_negativo(self):
        pagamento = _venda()
        pagamento.registrar_aprovacao(timezone.now() - timedelta(days=60))
        services.lancar_venda(pagamento, GatewayFalso())
        produtor = pagamento.rateio.produtor
        Repasse.objects.create(
            usuario=produtor, provedor="falso", centavos=8811, chave="r1"
        )
        Lancamento.objects.create(
            provedor="falso",
            usuario=produtor,
            tipo=Lancamento.Tipo.REPASSE,
            centavos=-8811,
            liberado_em=timezone.now(),
            chave="repasse-teste",
        )

        services.lancar_chargeback(pagamento)

        saldo = services.saldo(produtor, "falso")
        assert saldo.disponivel_centavos == -8811
        assert saldo.a_liberar_centavos == 0


class TestSaldo:
    def test_separa_disponivel_a_liberar_e_papel(self):
        usuario = UsuarioFactory()
        agora = timezone.now()
        for chave, papel, centavos, dias in (
            ("a", Papel.PRODUTOR, 1000, -1),
            ("b", Papel.PRODUTOR, 500, 5),
            ("c", Papel.AFILIADO, 300, -2),
        ):
            Lancamento.objects.create(
                provedor="falso",
                usuario=usuario,
                papel=papel,
                tipo=Lancamento.Tipo.VENDA,
                centavos=centavos,
                liberado_em=agora + timedelta(days=dias),
                chave=chave,
            )

        assert services.saldo(usuario, "falso", agora=agora) == services.SaldoLivro(
            1300, 500
        )
        assert services.saldo(
            usuario, "falso", papel=Papel.AFILIADO, agora=agora
        ) == services.SaldoLivro(300, 0)
        assert services.saldo(usuario, "outro", agora=agora) == services.SaldoLivro(
            0, 0
        )


class TestContas:
    def test_criar_conta_chama_o_gateway_uma_vez(self):
        usuario = UsuarioFactory()

        conta = services.criar_conta_recebimento(usuario, "falso")
        de_novo = services.criar_conta_recebimento(usuario, "falso")

        assert conta == de_novo
        assert conta.id_externo == f"rec_falso_{usuario.pk}"
        assert conta.situacao == SituacaoRecebedor.PENDENTE

    def test_atualizar_conta(self, caplog):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.PENDENTE)

        assert services.atualizar_conta(
            "falso", conta.id_externo, SituacaoRecebedor.ATIVA
        )
        assert not services.atualizar_conta(
            "falso", conta.id_externo, SituacaoRecebedor.ATIVA
        )
        assert not services.atualizar_conta("falso", "rec_x", SituacaoRecebedor.ATIVA)
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.ATIVA
        assert "não corresponde a nenhuma conta" in caplog.text

    def test_contagem_e_recebedores_sem_conta(self):
        com_conta = ProdutorFactory()
        sem_conta = ProdutorFactory(conta_recebimento=False)
        recusado = ProdutorFactory(conta_recebimento=False)
        ContaRecebimentoFactory(
            usuario=recusado.usuario, situacao=SituacaoRecebedor.RECUSADA
        )
        ProdutorFactory(usuario__is_active=False)

        assert services.contagem_produtores_com_conta("falso") == (1, 3)
        assert set(services.recebedores_sem_conta("falso")) == {sem_conta.usuario_id}
        assert com_conta.usuario_id in set(services.recebedores_sem_conta("outro"))

    def test_task_cria_a_conta_de_cada_produtor_sem_conta(self):
        produtores = [ProdutorFactory(conta_recebimento=False) for _ in range(2)]

        assert criar_contas_do_gateway.delay("falso").get() == 2

        for produtor in produtores:
            assert ContaRecebimento.objects.filter(
                usuario=produtor.usuario, provedor="falso"
            ).exists()


class TestRepasse:
    def _com_saldo(self, centavos=10000, situacao=SituacaoRecebedor.ATIVA):
        conta = ContaRecebimentoFactory(situacao=situacao)
        Lancamento.objects.create(
            provedor="falso",
            usuario=conta.usuario,
            papel=Papel.PRODUTOR,
            tipo=Lancamento.Tipo.VENDA,
            centavos=centavos,
            liberado_em=timezone.now() - timedelta(days=1),
            chave=f"venda-teste-{conta.pk}",
        )
        return conta.usuario

    def test_debita_o_saldo_e_chama_o_gateway(self):
        usuario = self._com_saldo()

        repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="saque-1")

        assert repasse.status == StatusRepasse.PENDENTE
        assert repasse.id_externo.startswith("rep_falso_")
        assert services.saldo(usuario, "falso").disponivel_centavos == 4000

    def test_e_idempotente_pela_chave(self):
        usuario = self._com_saldo()

        primeiro = services.solicitar_repasse(usuario, "falso", 6000, chave="saque-1")
        segundo = services.solicitar_repasse(usuario, "falso", 6000, chave="saque-1")

        assert primeiro == segundo
        assert Repasse.objects.count() == 1
        assert services.saldo(usuario, "falso").disponivel_centavos == 4000

    @pytest.mark.parametrize("centavos", [0, -1, 10001])
    def test_valor_invalido_ou_acima_do_disponivel(self, centavos):
        usuario = self._com_saldo()

        with pytest.raises(services.RepasseNaoPermitido):
            services.solicitar_repasse(usuario, "falso", centavos, chave="x")
        assert not Repasse.objects.exists()

    def test_conta_em_verificacao_nao_recebe_repasse(self):
        usuario = self._com_saldo(situacao=SituacaoRecebedor.PENDENTE)

        with pytest.raises(services.RepasseNaoPermitido):
            services.solicitar_repasse(usuario, "falso", 1000, chave="x")

    def test_repasse_que_falha_devolve_o_valor(self):
        usuario = self._com_saldo()
        repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="saque-1")

        assert services.atualizar_repasse(
            "falso", repasse.id_externo, StatusRepasse.FALHOU
        )
        # Status final: um segundo aviso não devolve de novo.
        assert not services.atualizar_repasse(
            "falso", repasse.id_externo, StatusRepasse.CONCLUIDO
        )
        assert services.saldo(usuario, "falso").disponivel_centavos == 10000

    def test_repasse_concluido(self):
        usuario = self._com_saldo()
        repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="saque-1")

        assert services.atualizar_repasse(
            "falso", repasse.id_externo, StatusRepasse.CONCLUIDO
        )
        repasse.refresh_from_db()
        assert repasse.status == StatusRepasse.CONCLUIDO
        assert services.saldo(usuario, "falso").disponivel_centavos == 4000


class TestSaque:
    """Taxa, mínimo e e-mails do saque (#9)."""

    def _com_saldo(self, centavos=10000):
        conta = ContaRecebimentoFactory()
        Lancamento.objects.create(
            provedor="falso",
            usuario=conta.usuario,
            papel=Papel.PRODUTOR,
            tipo=Lancamento.Tipo.VENDA,
            centavos=centavos,
            liberado_em=timezone.now() - timedelta(days=1),
            chave=f"venda-saque-{conta.pk}",
        )
        return conta.usuario

    @pytest.fixture
    def taxa(self):
        configuracao = ConfiguracaoPagamentos.carregar()
        configuracao.taxa_saque = Decimal("3.67")
        configuracao.save()

    @pytest.mark.usefixtures("taxa")
    def test_taxa_sai_do_valor_sacado(self):
        usuario = self._com_saldo()
        gateway = GatewayFalso()

        with patch("omiva.financeiro.services.obter_gateway", return_value=gateway):
            repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="s1")

        assert (repasse.centavos, repasse.taxa_centavos) == (5633, 367)
        assert [a["centavos"] for c, a in gateway.chamadas if c == "criar_repasse"] == [
            5633
        ]
        assert sorted(
            repasse.lancamentos.values_list("tipo", "centavos"), key=lambda t: t[0]
        ) == [
            (Lancamento.Tipo.REPASSE, -5633),
            (Lancamento.Tipo.TAXA_REPASSE, -367),
        ]
        assert services.saldo(usuario, "falso").disponivel_centavos == 4000

    @pytest.mark.usefixtures("taxa")
    def test_falha_devolve_o_valor_e_a_taxa(self):
        usuario = self._com_saldo()
        repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="s1")

        services.atualizar_repasse("falso", repasse.id_externo, StatusRepasse.FALHOU)

        assert services.saldo(usuario, "falso").disponivel_centavos == 10000

    def test_abaixo_do_minimo_e_recusado(self):
        usuario = self._com_saldo()

        with pytest.raises(services.RepasseNaoPermitido, match="saque mínimo"):
            services.solicitar_repasse(usuario, "falso", 999, chave="s1")
        assert not Repasse.objects.exists()

    def test_e_mails_do_saque(self, mailoutbox, django_capture_on_commit_callbacks):
        usuario = self._com_saldo()

        with django_capture_on_commit_callbacks(execute=True):
            repasse = services.solicitar_repasse(usuario, "falso", 6000, chave="s1")
        with django_capture_on_commit_callbacks(execute=True):
            services.atualizar_repasse(
                "falso", repasse.id_externo, StatusRepasse.CONCLUIDO
            )

        assert [m.to for m in mailoutbox] == [[usuario.email], [usuario.email]]
        assert [m.subject.split("] ")[-1] for m in mailoutbox] == [
            "Saque solicitado",
            "Saque concluído",
        ]
        assert "R$ 60,00 serão transferidos" in mailoutbox[0].body


class TestConferirSaldos:
    def test_sem_divergencia(self):
        pagamento = _aplicar(_venda(), Status.APROVADO)

        resultado = services.conferir_saldos()

        assert resultado == {"verificadas": 1, "divergentes": 0, "falhas": 0}
        assert (
            pagamento.rateio.produtor.contas_recebimento.get().divergencias.count() == 0
        )

    def test_divergencia_e_registrada_e_avisada(
        self, monkeypatch, django_capture_on_commit_callbacks
    ):
        _aplicar(_venda(), Status.APROVADO)
        monkeypatch.setattr(
            GatewayFalso, "consultar_saldo", lambda self, id_recebedor: Saldo(100, 0)
        )

        with django_capture_on_commit_callbacks(execute=True):
            resultado = services.conferir_saldos()

        assert resultado["divergentes"] == 1
        divergencia = DivergenciaSaldo.objects.get()
        assert divergencia.saldo_gateway_centavos == 100
        assert divergencia.saldo_livro_centavos == 8811
        assert divergencia.diferenca_centavos == -8711
        assert len(mail.outbox) == 1
        assert "1 conta(s) com divergência" in mail.outbox[0].subject

    def test_falha_de_consulta_nao_aborta(self, monkeypatch):
        ContaRecebimentoFactory()
        ContaRecebimentoFactory()

        def _falha(self, id_recebedor):
            raise ConsultaFalhou

        monkeypatch.setattr(GatewayFalso, "consultar_saldo", _falha)

        assert services.conferir_saldos() == {
            "verificadas": 0,
            "divergentes": 0,
            "falhas": 2,
        }

    def test_task_esta_agendada_no_beat(self):
        agenda = PeriodicTask.objects.get(name="financeiro-conferir-saldos")

        assert agenda.task == conferir_saldos.name
        assert agenda.enabled
        assert agenda.interval.schedule.run_every == timedelta(days=1)


class TestOpcoesDeParcelamento:
    def test_com_juros_ate_o_maximo(self):
        opcoes = services.opcoes_de_parcelamento(
            Decimal("100.00"), parcelas_sem_juros=1, parcelas_max=12
        )

        assert [o.parcelas for o in opcoes] == list(range(1, 13))
        assert not opcoes[0].com_juros
        assert opcoes[-1].com_juros
        assert opcoes[-1].total == Decimal("120.48")

    def test_sem_juros_ate_o_numero_do_produtor(self):
        opcoes = services.opcoes_de_parcelamento(
            Decimal("100.00"), parcelas_sem_juros=3, parcelas_max=12
        )

        assert [o.com_juros for o in opcoes[:4]] == [False, False, False, True]
        assert opcoes[2].total == Decimal("100.00")
        assert opcoes[2].valor_parcela == Decimal("33.33")

    def test_parcela_abaixo_do_minimo_do_painel_fica_de_fora(self):
        configuracao = ConfiguracaoPagamentos.carregar()
        configuracao.valor_minimo_parcela = Decimal("30.00")
        configuracao.save()

        opcoes = services.opcoes_de_parcelamento(
            Decimal("100.00"), parcelas_sem_juros=1, parcelas_max=12
        )

        assert [o.parcelas for o in opcoes] == [1, 2, 3]

    def test_a_vista_entra_mesmo_abaixo_do_minimo_da_parcela(self):
        opcoes = services.opcoes_de_parcelamento(
            Decimal("5.00"), parcelas_sem_juros=1, parcelas_max=12
        )

        assert [o.parcelas for o in opcoes] == [1]

    def test_sem_juros_que_nao_fecha_fica_de_fora(self):
        # R$ 10: a parte do produtor não cobre os juros de 12x sem juros.
        opcoes = services.opcoes_de_parcelamento(
            Decimal("10.00"), parcelas_sem_juros=12, parcelas_max=2
        )

        assert [(o.parcelas, o.com_juros) for o in opcoes] == [(1, False), (2, False)]

    def test_pedido_usa_as_parcelas_sem_juros_gravadas(self):
        pedido = PedidoComItemFactory(preco=Decimal("100.00"), parcelas_sem_juros=12)

        calculo = services.calcular_para_pedido(pedido, parcelas=12)

        assert calculo.sem_juros
        assert calculo.total_centavos == 100_00
        assert calculo.produtor_centavos == 67_63


class TestSimularSemJuros:
    def test_quanto_o_produtor_recebe(self):
        simulacao = services.simular_sem_juros(Decimal("100.00"), 12)

        assert simulacao[-1] == services.SimulacaoSemJuros(
            12, Decimal("67.63"), Decimal("20.48")
        )

    def test_preco_que_nao_cobre_os_juros(self):
        # R$ 2,25: a parte do produtor à vista (3 centavos) não cobre os juros.
        simulacao = services.simular_sem_juros(Decimal("2.25"), 3)

        assert simulacao == [
            services.SimulacaoSemJuros(2, None, None),
            services.SimulacaoSemJuros(3, None, None),
        ]

    def test_sem_preco(self):
        assert services.simular_sem_juros(Decimal("0"), 12) == []


class TestConferirDivergencia:
    def _divergencia(self):
        return DivergenciaSaldo.objects.create(
            conta=ContaRecebimentoFactory(),
            saldo_gateway_centavos=100,
            saldo_livro_centavos=200,
        )

    def test_marca_como_conferida_com_a_nota(self):
        divergencia = self._divergencia()
        equipe = UsuarioFactory(is_staff=True)

        services.conferir_divergencia(
            divergencia, "  Estorno em trânsito  ", por=equipe
        )

        divergencia.refresh_from_db()
        assert divergencia.conferida_em is not None
        assert divergencia.conferida_por == equipe
        assert divergencia.nota == "Estorno em trânsito"

    def test_nota_e_obrigatoria(self):
        divergencia = self._divergencia()

        with pytest.raises(ValidationError):
            services.conferir_divergencia(divergencia, "  ", por=UsuarioFactory())

        divergencia.refresh_from_db()
        assert divergencia.conferida_em is None

    def test_e_definitiva(self):
        divergencia = self._divergencia()
        services.conferir_divergencia(divergencia, "Ok", por=UsuarioFactory())

        with pytest.raises(ValidationError, match="já foi conferida"):
            services.conferir_divergencia(divergencia, "De novo", por=UsuarioFactory())


class TestConsultarConta:
    def test_grava_a_situacao_nova(self, monkeypatch):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        monkeypatch.setattr(
            GatewayFalso,
            "consultar_recebedor",
            lambda self, id_recebedor: Recebedor(id_recebedor, SituacaoRecebedor.ATIVA),
        )

        assert services.consultar_conta(conta) is True
        assert conta.situacao == SituacaoRecebedor.ATIVA

    def test_sem_mudanca(self):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)

        assert services.consultar_conta(conta) is False
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.RECUSADA

    def test_falha_sobe_e_sincronizar_so_loga(self, monkeypatch):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)

        def _falha(self, id_recebedor):
            raise ConsultaFalhou

        monkeypatch.setattr(GatewayFalso, "consultar_recebedor", _falha)

        with pytest.raises(ConsultaFalhou):
            services.consultar_conta(conta)
        assert services.sincronizar_conta(conta) == conta
