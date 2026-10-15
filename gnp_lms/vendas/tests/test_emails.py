"""E-mails ao comprador disparados pelo fechamento do pedido (issue #245):
checkout do cliente e pedido criado pela equipe."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Pedido

pytestmark = pytest.mark.django_db


@pytest.fixture
def modulo():
    return ModuloFactory(nome="Módulo de Teste", preco=Decimal("100.00"))


class TestCheckout:
    def _checkout(self, client, modulo):
        client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
        return client.post(reverse("vendas:pedido_checkout"))

    def test_envia_o_resumo_com_o_link_do_pedido(
        self, client, modulo, mailoutbox, settings, django_capture_on_commit_callbacks
    ):
        settings.URL_BASE = "https://cursos.exemplo.com.br"
        usuario = UsuarioFactory()
        client.force_login(usuario)

        with django_capture_on_commit_callbacks(execute=True):
            self._checkout(client, modulo)

        pedido = Pedido.objects.get()
        (email,) = mailoutbox
        assert email.to == [usuario.email]
        assert email.subject.endswith(f"Pedido #{pedido.pk} recebido")
        html = email.alternatives[0].content
        url = "https://cursos.exemplo.com.br" + reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        prazo = timezone.localtime(pedido.prazo_pagamento).strftime("%d/%m/%Y %H:%M")
        for corpo in (email.body, html):
            assert f"pedido #{pedido.pk}" in corpo
            assert "Módulo de Teste" in corpo
            assert "R$ 100,00" in corpo
            assert "Pagar agora" in corpo
            assert url in corpo
            assert f"conclua o pagamento até {prazo}" in corpo

    def test_checkout_barrado_nao_envia(
        self, client, modulo, mailoutbox, django_capture_on_commit_callbacks
    ):
        client.force_login(UsuarioFactory())
        client.post(reverse("vendas:carrinho_item_adicionar"), {"modulo_id": modulo.pk})
        modulo.preco = Decimal("120.00")
        modulo.save()

        with django_capture_on_commit_callbacks(execute=True):
            client.post(reverse("vendas:pedido_checkout"))

        assert not Pedido.objects.exists()
        assert mailoutbox == []


class TestPedidoAdmin:
    def _criar(self, admin_client, usuario, modulo, *, pular_pagamento):
        dados = {
            "usuario": usuario.pk,
            "itens-TOTAL_FORMS": "1",
            "itens-INITIAL_FORMS": "0",
            "itens-MIN_NUM_FORMS": "0",
            "itens-MAX_NUM_FORMS": "1000",
            "itens-0-produto": f"modulo:{modulo.pk}",
        }
        if pular_pagamento:
            dados["pular_pagamento"] = "on"
        return admin_client.post(reverse("vendas:pedido_admin_criar"), dados)

    def test_sem_pular_pagamento_envia_o_pedido_criado(
        self, admin_client, modulo, mailoutbox, django_capture_on_commit_callbacks
    ):
        usuario = UsuarioFactory()

        with django_capture_on_commit_callbacks(execute=True):
            self._criar(admin_client, usuario, modulo, pular_pagamento=False)

        pedido = Pedido.objects.get()
        (email,) = mailoutbox
        assert email.to == [usuario.email]
        assert email.subject.endswith(f"Pedido #{pedido.pk} recebido")
        assert not pedido.pagamentos.exists()

    def test_pular_pagamento_aprova_pela_maquina_de_estados_e_envia_a_confirmacao(
        self, admin_client, modulo, mailoutbox, django_capture_on_commit_callbacks
    ):
        usuario = UsuarioFactory()

        with django_capture_on_commit_callbacks(execute=True):
            self._criar(admin_client, usuario, modulo, pular_pagamento=True)

        pedido = Pedido.objects.get()
        pagamento = pedido.pagamentos.get()
        assert pagamento.provedor == Pagamento.Provedor.MANUAL
        assert pagamento.status == Pagamento.Status.APROVADO
        assert pagamento.valor == Decimal("100.00")
        evento = pagamento.eventos.get()
        assert evento.origem == PagamentoEvento.Origem.ADMIN
        assert evento.tipo_evento == "pular_pagamento"
        assert list(pedido.historico.values_list("status_anterior", "status_novo")) == [
            ("", "pago")
        ]
        assert ModuloUsuario.objects.filter(usuario=usuario, modulo=modulo).exists()
        (email,) = mailoutbox
        assert email.to == [usuario.email]
        assert email.subject.endswith(f"Pagamento do pedido #{pedido.pk} confirmado")
