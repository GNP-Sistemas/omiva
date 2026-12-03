from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import UsuarioFactory
from omiva.vendas.forms import CupomForm
from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoDesconto
from omiva.vendas.tests.factories import CupomFactory
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# 1) Criação do cupom: validações de formulário (admin)
# ---------------------------------------------------------------------------
class TestCupomForm:
    """Regras aplicadas ao cadastrar/editar um cupom, antes mesmo dele
    poder ser usado (CupomForm.clean, omiva/vendas/forms.py)."""

    def _dados(self, **overrides):
        dados = {
            "codigo": "PROMO10",
            "tipo": "percentual",
            "valor": "10",
            "data_inicio": "",
            "data_fim": "",
            "uso_maximo": "",
            "ativo": "on",
        }
        dados.update(overrides)
        return dados

    def test_cupom_com_dados_validos_e_aceito(self):
        form = CupomForm(data=self._dados())

        assert form.is_valid(), form.errors

    def test_data_fim_anterior_a_data_inicio_e_invalida(self):
        agora = timezone.now()
        form = CupomForm(
            data=self._dados(
                data_inicio=agora.strftime("%Y-%m-%dT%H:%M"),
                data_fim=(agora - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            )
        )

        assert not form.is_valid()
        assert "data_fim" in form.errors

    def test_data_fim_igual_a_data_inicio_e_invalida(self):
        valor = timezone.now().strftime("%Y-%m-%dT%H:%M")
        form = CupomForm(data=self._dados(data_inicio=valor, data_fim=valor))

        assert not form.is_valid()
        assert "data_fim" in form.errors

    def test_valor_zero_e_invalido(self):
        form = CupomForm(data=self._dados(valor="0"))

        assert not form.is_valid()
        assert "valor" in form.errors

    def test_valor_negativo_e_invalido(self):
        form = CupomForm(data=self._dados(valor="-5"))

        assert not form.is_valid()
        assert "valor" in form.errors

    def test_desconto_percentual_acima_de_100_e_invalido(self):
        form = CupomForm(data=self._dados(tipo="percentual", valor="150"))

        assert not form.is_valid()
        assert "valor" in form.errors

    def test_desconto_fixo_acima_de_100_e_valido(self):
        """O limite de 100 só vale para percentual; um cupom fixo pode ter
        qualquer valor positivo."""
        form = CupomForm(data=self._dados(tipo="fixo", valor="150"))

        assert form.is_valid(), form.errors

    def test_codigo_duplicado_e_invalido(self):
        CupomFactory(codigo="REPETIDO")
        form = CupomForm(data=self._dados(codigo="REPETIDO"))

        assert not form.is_valid()
        assert "codigo" in form.errors


class TestCupomCriarView:
    """Só quem tem a permissão vendas.add_cupom pode cadastrar cupons."""

    def test_anonimo_e_redirecionado_para_login(self, client):
        response = client.get(reverse("vendas:cupom_criar"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_usuario_sem_permissao_recebe_403(self, client):
        client.force_login(UsuarioFactory())

        response = client.get(reverse("vendas:cupom_criar"))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_usuario_com_permissao_cria_cupom(self, client):
        client.force_login(UsuarioFactory(is_superuser=True))

        response = client.post(
            reverse("vendas:cupom_criar"),
            {
                "codigo": "BEMVINDO10",
                "tipo": "percentual",
                "valor": "10",
                "data_inicio": "",
                "data_fim": "",
                "uso_maximo": "",
                "ativo": "on",
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert Cupom.objects.filter(codigo="BEMVINDO10").exists()


# ---------------------------------------------------------------------------
# 2) Regras do desconto: um cupom por pedido e desconto limitado ao valor
# ---------------------------------------------------------------------------
class TestCupomUnicoPorPedido:
    def test_constraint_no_banco_impede_cupom_duplicado_no_pedido(self):
        pedido = Pedido.objects.create(usuario=UsuarioFactory())
        cupom = CupomFactory()
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))

        with pytest.raises(IntegrityError):
            PedidoDesconto.objects.create(
                pedido=pedido, cupom=cupom, valor=Decimal("1.00")
            )


class TestCalcularDesconto:
    def test_percentual(self):
        cupom = CupomFactory(tipo="percentual", valor=Decimal("10.00"))

        assert cupom.calcular_desconto(Decimal("100.00")) == Decimal("10.00")

    def test_fixo(self):
        cupom = CupomFactory(tipo="fixo", valor=Decimal("15.00"))

        assert cupom.calcular_desconto(Decimal("100.00")) == Decimal("15.00")

    def test_fixo_maior_que_a_base_zera_sem_negativar(self):
        cupom = CupomFactory(tipo="fixo", valor=Decimal("50.00"))

        assert cupom.calcular_desconto(Decimal("10.00")) == Decimal("10.00")

    def test_percentual_e_arredondado_em_centavos(self):
        cupom = CupomFactory(tipo="percentual", valor=Decimal("33.00"))

        assert cupom.calcular_desconto(Decimal("9.99")) == Decimal("3.30")

    def test_recalcular_preco_do_pedido_nunca_fica_negativo(self):
        pedido = PedidoFactory()
        pedido.itens.create(produto=ProdutoFactory(), preco=Decimal("10.00"))
        PedidoDesconto.objects.create(
            pedido=pedido, cupom=CupomFactory(), valor=Decimal("25.00")
        )

        pedido.recalcular_preco()

        assert pedido.preco == Decimal("0.00")


# ---------------------------------------------------------------------------
# 5b) Usos consumidos (issue #119): só pedidos pagos, pendentes recentes ou
#     recém-fechados reservam um uso do cupom.
# ---------------------------------------------------------------------------
class TestUsosConsumidos:
    """Janelas padrão de ConfiguracaoVendas: 30 min após o checkout e 24 h
    com pagamento PENDENTE."""

    def _pedido_com_cupom(self, cupom, *, criado_ha=timedelta(0)):
        pedido = PedidoFactory()
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))
        # data_criacao é auto_now_add: só dá para envelhecer via update().
        Pedido.objects.filter(pk=pedido.pk).update(
            data_criacao=timezone.now() - criado_ha
        )
        return pedido

    def _pagamento(self, pedido, status, *, criado_ha=timedelta(0)):
        pagamento = PagamentoFactory(pedido=pedido, status=status)
        Pagamento.objects.filter(pk=pagamento.pk).update(
            data_criacao=timezone.now() - criado_ha
        )
        return pagamento

    def test_pedido_recem_fechado_sem_pagamento_conta(self):
        cupom = CupomFactory()
        self._pedido_com_cupom(cupom, criado_ha=timedelta(minutes=29))

        assert cupom.usos_consumidos() == 1

    def test_pedido_abandonado_sem_pagamento_nao_conta(self):
        cupom = CupomFactory()
        self._pedido_com_cupom(cupom, criado_ha=timedelta(minutes=31))

        assert cupom.usos_consumidos() == 0

    @pytest.mark.parametrize(
        "status", [Pagamento.Status.APROVADO, Pagamento.Status.EM_DISPUTA]
    )
    def test_pagamento_aprovado_ou_em_disputa_conta_para_sempre(self, status):
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom, criado_ha=timedelta(days=90))
        self._pagamento(pedido, status, criado_ha=timedelta(days=90))

        assert cupom.usos_consumidos() == 1

    def test_pedido_cancelado_libera_o_uso_na_hora(self):
        """Issue #155: o pedido cancelado por vencer o prazo não espera as
        janelas de reserva para liberar o cupom."""
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom, criado_ha=timedelta(minutes=5))
        Pedido.objects.filter(pk=pedido.pk).update(cancelado_em=timezone.now())

        assert cupom.usos_consumidos() == 0

    def test_pagamento_pendente_recente_conta(self):
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=23))
        self._pagamento(
            pedido, Pagamento.Status.PENDENTE, criado_ha=timedelta(hours=23)
        )

        assert cupom.usos_consumidos() == 1

    def test_pagamento_pendente_antigo_nao_conta(self):
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=25))
        self._pagamento(
            pedido, Pagamento.Status.PENDENTE, criado_ha=timedelta(hours=25)
        )

        assert cupom.usos_consumidos() == 0

    @pytest.mark.parametrize(
        "status",
        [
            Pagamento.Status.RECUSADO,
            Pagamento.Status.CANCELADO,
            Pagamento.Status.ESTORNADO,
            Pagamento.Status.CHARGEBACK,
        ],
    )
    def test_pagamento_recusado_cancelado_ou_estornado_libera_o_uso(self, status):
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=1))
        self._pagamento(pedido, status, criado_ha=timedelta(hours=1))

        assert cupom.usos_consumidos() == 0

    def test_varias_tentativas_de_pagamento_contam_um_uso_so(self):
        cupom = CupomFactory()
        pedido = self._pedido_com_cupom(cupom)
        self._pagamento(pedido, Pagamento.Status.RECUSADO)
        self._pagamento(pedido, Pagamento.Status.PENDENTE)
        self._pagamento(pedido, Pagamento.Status.APROVADO)

        assert cupom.usos_consumidos() == 1

    def test_janelas_vem_da_configuracao_de_vendas(self):
        configuracao = ConfiguracaoVendas.carregar()
        configuracao.cupom_reserva_checkout_minutos = 5
        configuracao.cupom_reserva_pendente_horas = 72
        configuracao.save()
        cupom = CupomFactory()
        self._pedido_com_cupom(cupom, criado_ha=timedelta(minutes=10))
        boleto = self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=48))
        self._pagamento(
            boleto, Pagamento.Status.PENDENTE, criado_ha=timedelta(hours=48)
        )

        assert cupom.usos_consumidos() == 1

    def test_esgotado_para_desconsidera_o_proprio_pedido(self):
        cupom = CupomFactory(uso_maximo=1)
        pedido = self._pedido_com_cupom(cupom)

        assert cupom.esgotado
        assert not cupom.esgotado_para(pedido)

    def test_pedido_abandonado_nao_esgota_o_cupom(self):
        cupom = CupomFactory(uso_maximo=1)
        self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=2))

        assert not cupom.esgotado
