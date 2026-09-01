from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.forms import CupomForm
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoDesconto
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoDesconto
from gnp_lms.vendas.tests.factories import CupomFactory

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
            PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))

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
            PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=Decimal("1.00"))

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
