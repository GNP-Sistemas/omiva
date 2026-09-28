from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.urls import reverse

from gnp_lms.core.models import ConfiguracaoVendas
from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


class TestConfiguracaoVendas:
    def test_carregar_cria_o_registro_com_os_defaults(self):
        configuracao = ConfiguracaoVendas.carregar()

        assert configuracao.pk == 1
        assert configuracao.cupom_reserva_checkout_minutos == 30
        assert configuracao.cupom_reserva_pendente_horas == 24
        assert configuracao.valor_minimo_pedido == Decimal("0.50")

    def test_nunca_existe_mais_de_um_registro(self):
        ConfiguracaoVendas.carregar()
        ConfiguracaoVendas(cupom_reserva_pendente_horas=72).save()

        assert ConfiguracaoVendas.objects.count() == 1
        assert ConfiguracaoVendas.carregar().cupom_reserva_pendente_horas == 72


class TestConfiguracaoVendasAdmin:
    @pytest.fixture
    def admin(self, client):
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=True))
        return client

    def test_lista_abre_direto_o_formulario_do_registro_unico(self, admin):
        response = admin.get(reverse("admin:core_configuracaovendas_changelist"))

        assert response.status_code == HTTPStatus.OK
        assert response.context["original"] == ConfiguracaoVendas.carregar()

    def test_salvar_pela_lista_atualiza_o_registro(self, admin):
        admin.post(
            reverse("admin:core_configuracaovendas_changelist"),
            {
                "cupom_reserva_checkout_minutos": 15,
                "cupom_reserva_pendente_horas": 72,
                "valor_minimo_pedido": "20.00",
                "pedido_prazo_pagamento_horas": 48,
            },
        )

        configuracao = ConfiguracaoVendas.carregar()
        assert configuracao.cupom_reserva_checkout_minutos == 15
        assert configuracao.cupom_reserva_pendente_horas == 72
        assert configuracao.valor_minimo_pedido == Decimal("20.00")
        assert configuracao.pedido_prazo_pagamento_horas == 48

    def test_rejeita_valor_minimo_abaixo_do_piso_da_stripe(self, admin):
        response = admin.post(
            reverse("admin:core_configuracaovendas_changelist"),
            {
                "cupom_reserva_checkout_minutos": 30,
                "cupom_reserva_pendente_horas": 24,
                "valor_minimo_pedido": "0.49",
                "pedido_prazo_pagamento_horas": 24,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert "valor_minimo_pedido" in response.context["adminform"].form.errors

    def test_rejeita_prazo_de_pagamento_zerado(self, admin):
        response = admin.post(
            reverse("admin:core_configuracaovendas_changelist"),
            {
                "cupom_reserva_checkout_minutos": 30,
                "cupom_reserva_pendente_horas": 24,
                "valor_minimo_pedido": "0.50",
                "pedido_prazo_pagamento_horas": 0,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert (
            "pedido_prazo_pagamento_horas" in response.context["adminform"].form.errors
        )
        assert ConfiguracaoVendas.carregar().valor_minimo_pedido == Decimal("0.50")

    def test_nao_permite_adicionar_outro_nem_apagar(self, admin):
        configuracao = ConfiguracaoVendas.carregar()

        adicionar = admin.get(reverse("admin:core_configuracaovendas_add"))
        apagar = admin.get(
            reverse("admin:core_configuracaovendas_delete", args=[configuracao.pk])
        )

        assert adicionar.status_code == HTTPStatus.FORBIDDEN
        assert apagar.status_code == HTTPStatus.FORBIDDEN
