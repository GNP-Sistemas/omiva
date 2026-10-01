from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.core.models import ConfiguracaoVendas
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.forms import CupomForm
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoDesconto
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoDesconto
from gnp_lms.vendas.tests.factories import CupomFactory
from gnp_lms.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00")):
    """Simula o usuário adicionando um módulo ao carrinho e devolve o
    Carrinho da sessão (o mesmo que a view usaria em seguida)."""
    modulo = ModuloFactory(preco=preco)
    client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
    return Carrinho.objects.get(pk=client.session["carrinho_id"])


def _aplicar_cupom(client, codigo):
    return client.post(reverse("vendas:carrinho_cupom_aplicar"), {"codigo": codigo})


# ---------------------------------------------------------------------------
# 1) Criação do cupom: validações de formulário (admin)
# ---------------------------------------------------------------------------
class TestCupomForm:
    """Regras aplicadas ao cadastrar/editar um cupom, antes mesmo dele
    poder ser usado (CupomForm.clean, gnp_lms/vendas/forms.py)."""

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
# 2) Uso do cupom pelo usuário no carrinho: CarrinhoCupomAplicarView
# ---------------------------------------------------------------------------
class TestCarrinhoCupomAplicarView:
    def test_cupom_percentual_valido_aplica_desconto_correto(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
        cupom = CupomFactory(tipo="percentual", valor=Decimal("10.00"))

        response = _aplicar_cupom(client, cupom.codigo)

        assert response.status_code == HTTPStatus.FOUND
        carrinho.refresh_from_db()
        assert carrinho.descontos.get().valor == Decimal("10.00")
        assert carrinho.preco == Decimal("90.00")

    def test_cupom_fixo_valido_aplica_desconto_correto(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
        cupom = CupomFactory(tipo="fixo", valor=Decimal("15.00"))

        response = _aplicar_cupom(client, cupom.codigo)

        assert response.status_code == HTTPStatus.FOUND
        carrinho.refresh_from_db()
        assert carrinho.descontos.get().valor == Decimal("15.00")
        assert carrinho.preco == Decimal("85.00")

    def test_codigo_inexistente_nao_aplica_desconto(self, client):
        _adicionar_modulo_ao_carrinho(client)

        response = _aplicar_cupom(client, "NAO-EXISTE")

        assert "Cupom inválido ou expirado." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_codigo_em_branco_mostra_mensagem_generica(self, client):
        _adicionar_modulo_ao_carrinho(client)

        response = _aplicar_cupom(client, "")

        assert "Informe um código de cupom." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_cupom_inativo_e_rejeitado(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(ativo=False)

        response = _aplicar_cupom(client, cupom.codigo)

        assert "Cupom inválido ou expirado." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_cupom_antes_do_periodo_de_validade_e_rejeitado(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(data_inicio=timezone.now() + timedelta(days=1))

        response = _aplicar_cupom(client, cupom.codigo)

        assert "Cupom inválido ou expirado." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_cupom_depois_do_periodo_de_validade_e_rejeitado(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(data_fim=timezone.now() - timedelta(days=1))

        response = _aplicar_cupom(client, cupom.codigo)

        assert "Cupom inválido ou expirado." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_cupom_dentro_do_periodo_de_validade_e_aceito(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(
            data_inicio=timezone.now() - timedelta(days=1),
            data_fim=timezone.now() + timedelta(days=1),
        )

        response = _aplicar_cupom(client, cupom.codigo)

        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(response)
        assert CarrinhoDesconto.objects.filter(cupom=cupom).exists()

    def test_cupom_sem_periodo_definido_e_sempre_valido(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(data_inicio=None, data_fim=None)

        response = _aplicar_cupom(client, cupom.codigo)

        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(response)

    def test_cupom_esgotado_e_rejeitado(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(uso_maximo=2)
        for _i in range(2):
            pedido = Pedido.objects.create(usuario=UsuarioFactory())
            PedidoDesconto.objects.create(
                pedido=pedido, cupom=cupom, valor=Decimal("1.00")
            )

        response = _aplicar_cupom(client, cupom.codigo)

        assert "Cupom esgotado." in _mensagens(response)
        assert not CarrinhoDesconto.objects.exists()

    def test_cupom_com_uso_disponivel_e_aceito(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(uso_maximo=2)
        pedido = Pedido.objects.create(usuario=UsuarioFactory())
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))

        response = _aplicar_cupom(client, cupom.codigo)

        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(response)

    def test_cupom_sem_limite_de_uso_e_sempre_aceito(self, client):
        _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory(uso_maximo=None)
        for _i in range(50):
            pedido = Pedido.objects.create(usuario=UsuarioFactory())
            PedidoDesconto.objects.create(
                pedido=pedido, cupom=cupom, valor=Decimal("1.00")
            )

        response = _aplicar_cupom(client, cupom.codigo)

        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(response)


# ---------------------------------------------------------------------------
# 3) Ponta a ponta: aplicar o cupom, fechar o pedido e ver o limite de uso
#    global ser consumido de fato por outro usuário depois.
# ---------------------------------------------------------------------------
class TestUsoDoCupomPontaAPonta:
    def test_primeiro_usuario_usa_cupom_de_uso_unico_e_segundo_e_bloqueado(self):
        cupom = CupomFactory(uso_maximo=1, tipo="percentual", valor=Decimal("10.00"))

        # Usuário 1: adiciona ao carrinho, aplica o cupom, fecha o pedido.
        usuario_1 = UsuarioFactory()
        cliente_1 = Client()
        cliente_1.force_login(usuario_1)
        _adicionar_modulo_ao_carrinho(cliente_1, preco=Decimal("100.00"))
        resposta_aplicar = _aplicar_cupom(cliente_1, cupom.codigo)
        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(resposta_aplicar)

        resposta_checkout = cliente_1.post(reverse("vendas:pedido_checkout"))
        assert resposta_checkout.status_code == HTTPStatus.FOUND
        assert PedidoDesconto.objects.filter(cupom=cupom).count() == 1

        # Usuário 2: tenta usar o mesmo cupom depois que a única vaga de uso
        # já foi consumida pelo usuário 1.
        usuario_2 = UsuarioFactory()
        cliente_2 = Client()
        cliente_2.force_login(usuario_2)
        _adicionar_modulo_ao_carrinho(cliente_2, preco=Decimal("100.00"))
        resposta_usuario_2 = _aplicar_cupom(cliente_2, cupom.codigo)

        assert "Cupom esgotado." in _mensagens(resposta_usuario_2)
        assert not CarrinhoDesconto.objects.filter(
            carrinho__usuario=usuario_2, cupom=cupom
        ).exists()


# ---------------------------------------------------------------------------
# 4) Regras de segurança do cupom: unicidade por carrinho, desconto limitado
#    ao subtotal, revalidação com lock no checkout e preço mínimo.
# ---------------------------------------------------------------------------
class TestCupomUnicoPorCarrinho:
    def test_mesmo_cupom_duas_vezes_nao_empilha_desconto(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
        cupom = CupomFactory(tipo="percentual", valor=Decimal("40.00"))

        _aplicar_cupom(client, cupom.codigo)
        response = _aplicar_cupom(client, cupom.codigo)

        assert f"O cupom {cupom.codigo} já está aplicado." in _mensagens(response)
        carrinho.refresh_from_db()
        assert carrinho.descontos.count() == 1
        assert carrinho.preco == Decimal("60.00")

    def test_aplicar_outro_cupom_substitui_o_anterior(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
        primeiro = CupomFactory(tipo="percentual", valor=Decimal("40.00"))
        segundo = CupomFactory(tipo="fixo", valor=Decimal("5.00"))

        _aplicar_cupom(client, primeiro.codigo)
        _aplicar_cupom(client, segundo.codigo)

        carrinho.refresh_from_db()
        assert list(carrinho.descontos.values_list("cupom", flat=True)) == [segundo.pk]
        assert carrinho.preco == Decimal("95.00")

    def test_constraint_no_banco_impede_cupom_duplicado_no_carrinho(self, client):
        from django.db import IntegrityError

        carrinho = _adicionar_modulo_ao_carrinho(client)
        cupom = CupomFactory()
        CarrinhoDesconto.objects.create(
            carrinho=carrinho, cupom=cupom, valor=Decimal("1.00")
        )

        with pytest.raises(IntegrityError):
            CarrinhoDesconto.objects.create(
                carrinho=carrinho, cupom=cupom, valor=Decimal("1.00")
            )

    def test_constraint_no_banco_impede_cupom_duplicado_no_pedido(self):
        from django.db import IntegrityError

        pedido = Pedido.objects.create(usuario=UsuarioFactory())
        cupom = CupomFactory()
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))

        with pytest.raises(IntegrityError):
            PedidoDesconto.objects.create(
                pedido=pedido, cupom=cupom, valor=Decimal("1.00")
            )


class TestDescontoLimitadoAoSubtotal:
    def test_cupom_fixo_maior_que_subtotal_zera_o_preco_sem_negativar(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("10.00"))
        cupom = CupomFactory(tipo="fixo", valor=Decimal("15.00"))

        _aplicar_cupom(client, cupom.codigo)

        carrinho.refresh_from_db()
        assert carrinho.descontos.get().valor == Decimal("10.00")
        assert carrinho.preco == Decimal("0.00")

    def test_percentual_e_calculado_sobre_o_valor_restante_e_arredondado(self, client):
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("9.99"))
        cupom = CupomFactory(tipo="percentual", valor=Decimal("33.00"))

        _aplicar_cupom(client, cupom.codigo)

        carrinho.refresh_from_db()
        assert carrinho.descontos.get().valor == Decimal("3.30")
        assert carrinho.preco == Decimal("6.69")

    def test_checkout_e_bloqueado_abaixo_do_valor_minimo(self, client):
        client.force_login(UsuarioFactory())
        carrinho = _adicionar_modulo_ao_carrinho(client, preco=Decimal("10.00"))
        cupom = CupomFactory(tipo="fixo", valor=Decimal("15.00"))
        _aplicar_cupom(client, cupom.codigo)

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("vendas:carrinho_detalhar")
        assert "O valor mínimo para finalizar a compra é R$ 0,50." in _mensagens(
            response
        )
        assert not Pedido.objects.exists()
        assert client.session["carrinho_id"] == carrinho.pk

    def test_checkout_passa_no_valor_minimo_exato(self, client):
        client.force_login(UsuarioFactory())
        _adicionar_modulo_ao_carrinho(client, preco=Decimal("0.50"))

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.FOUND
        assert Pedido.objects.get().preco == Decimal("0.50")

    def test_checkout_usa_o_valor_minimo_configurado_no_admin(self, client):
        configuracao = ConfiguracaoVendas.carregar()
        configuracao.valor_minimo_pedido = Decimal("20.00")
        configuracao.save()
        client.force_login(UsuarioFactory())
        _adicionar_modulo_ao_carrinho(client, preco=Decimal("10.00"))

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert "O valor mínimo para finalizar a compra é R$ 20,00." in _mensagens(
            response
        )
        assert not Pedido.objects.exists()


class TestRevalidacaoDoCupomNoCheckout:
    def _carrinho_com_cupom(self, cupom):
        client = Client()
        client.force_login(UsuarioFactory())
        _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
        resposta = _aplicar_cupom(client, cupom.codigo)
        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(resposta)
        return client

    def test_cupom_esgotado_entre_aplicar_e_checkout_e_rejeitado(self):
        cupom = CupomFactory(uso_maximo=1)
        client = self._carrinho_com_cupom(cupom)
        # Outro pedido consome a única vaga enquanto o carrinho esperava.
        outro_pedido = Pedido.objects.create(usuario=UsuarioFactory())
        PedidoDesconto.objects.create(
            pedido=outro_pedido, cupom=cupom, valor=Decimal("1.00")
        )

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.url == reverse("vendas:carrinho_detalhar")
        assert f"O cupom {cupom.codigo} não está mais disponível." in _mensagens(
            response
        )
        assert Pedido.objects.count() == 1  # só o "outro pedido"
        carrinho = Carrinho.objects.get(pk=client.session["carrinho_id"])
        assert not carrinho.descontos.exists()
        assert carrinho.preco == Decimal("100.00")

    def test_cupom_desativado_entre_aplicar_e_checkout_e_rejeitado(self):
        cupom = CupomFactory()
        client = self._carrinho_com_cupom(cupom)
        cupom.ativo = False
        cupom.save()

        response = client.post(reverse("vendas:pedido_checkout"))

        assert f"O cupom {cupom.codigo} não está mais disponível." in _mensagens(
            response
        )
        assert not Pedido.objects.exists()

    def test_cupom_valido_no_checkout_gera_pedido_com_desconto(self):
        cupom = CupomFactory(tipo="percentual", valor=Decimal("10.00"))
        client = self._carrinho_com_cupom(cupom)

        response = client.post(reverse("vendas:pedido_checkout"))

        pedido = Pedido.objects.get()
        assert response.url == reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        assert pedido.descontos.get().cupom == cupom
        assert pedido.preco == Decimal("90.00")


@pytest.mark.django_db(transaction=True)
class TestConcorrenciaDoUsoMaximo:
    """Dois checkouts simultâneos disputando o último uso de um cupom: o
    select_for_update no Cupom serializa os dois e só um passa."""

    def test_dois_checkouts_simultaneos_com_um_uso_restante_so_um_passa(self):
        import threading

        from django.db import connection

        cupom = CupomFactory(uso_maximo=1, tipo="percentual", valor=Decimal("10.00"))
        clientes = []
        for _i in range(2):
            client = Client()
            client.force_login(UsuarioFactory())
            _adicionar_modulo_ao_carrinho(client, preco=Decimal("100.00"))
            _aplicar_cupom(client, cupom.codigo)
            clientes.append(client)

        barreira = threading.Barrier(2)
        respostas = []

        def checkout(client):
            try:
                barreira.wait()
                respostas.append(client.post(reverse("vendas:pedido_checkout")))
            finally:
                connection.close()

        threads = [
            threading.Thread(target=checkout, args=(client,)) for client in clientes
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(respostas) == 2
        assert PedidoDesconto.objects.filter(cupom=cupom).count() == 1
        assert Pedido.objects.count() == 1
        mensagens = [m for r in respostas for m in _mensagens(r)]
        assert f"O cupom {cupom.codigo} não está mais disponível." in mensagens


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

    def test_pedido_abandonado_nao_esgota_o_cupom_para_outro_cliente(self, client):
        cupom = CupomFactory(uso_maximo=1)
        self._pedido_com_cupom(cupom, criado_ha=timedelta(hours=2))
        _adicionar_modulo_ao_carrinho(client)

        response = _aplicar_cupom(client, cupom.codigo)

        assert f"Cupom {cupom.codigo} aplicado." in _mensagens(response)


# ---------------------------------------------------------------------------
# 6) Rate limiting (issue #109): CarrinhoCupomAplicarView e PedidoCheckoutView
# ---------------------------------------------------------------------------
class TestCarrinhoCupomAplicarViewRateLimit:
    @pytest.fixture(autouse=True)
    def _ratelimit_ligado(self, settings):
        settings.RATELIMIT_ENABLE = True
        cache.clear()

    def test_decimo_primeiro_post_no_minuto_recebe_429(self, client):
        _adicionar_modulo_ao_carrinho(client)

        for _ in range(10):
            response = _aplicar_cupom(client, "INEXISTENTE")
            assert response.status_code == HTTPStatus.FOUND

        response = _aplicar_cupom(client, "INEXISTENTE")

        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS

    def test_usuarios_em_ips_diferentes_nao_compartilham_o_balde(self, client):
        """key="ip" e key="user_or_ip" são independentes: o teste varia os
        dois ao mesmo tempo (usuário e IP) pra provar que nenhum dos dois
        baldes é compartilhado."""
        client.force_login(UsuarioFactory())
        _adicionar_modulo_ao_carrinho(client)
        for _ in range(10):
            client.post(
                reverse("vendas:carrinho_cupom_aplicar"),
                {"codigo": "INEXISTENTE"},
                REMOTE_ADDR="10.0.0.1",
            )

        outro_client = Client()
        outro_client.force_login(UsuarioFactory())
        _adicionar_modulo_ao_carrinho(outro_client)

        response = outro_client.post(
            reverse("vendas:carrinho_cupom_aplicar"),
            {"codigo": "INEXISTENTE"},
            REMOTE_ADDR="10.0.0.2",
        )

        assert response.status_code == HTTPStatus.FOUND


class TestPedidoCheckoutViewRateLimit:
    @pytest.fixture(autouse=True)
    def _ratelimit_ligado(self, settings):
        settings.RATELIMIT_ENABLE = True
        cache.clear()

    def test_decimo_primeiro_post_no_minuto_recebe_429(self, client):
        client.force_login(UsuarioFactory())

        for _ in range(10):
            response = client.post(reverse("vendas:pedido_checkout"))
            assert response.status_code == HTTPStatus.FOUND

        response = client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS

    def test_usuarios_diferentes_nao_compartilham_o_balde(self, client):
        client.force_login(UsuarioFactory())
        for _ in range(10):
            client.post(reverse("vendas:pedido_checkout"))

        outro_client = Client()
        outro_client.force_login(UsuarioFactory())

        response = outro_client.post(reverse("vendas:pedido_checkout"))

        assert response.status_code == HTTPStatus.FOUND
