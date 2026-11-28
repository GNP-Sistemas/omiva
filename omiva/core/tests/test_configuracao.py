from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from omiva.core.models import ConfiguracaoSistema
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


class TestConfiguracaoSistema:
    def test_defaults_reproduzem_o_visual_anterior(self):
        configuracao = ConfiguracaoSistema.carregar()

        assert configuracao.cor_primaria == "#4c1d95"
        assert configuracao.login_titulo == (
            "Conhecimento prático para você se destacar na carreira."
        )
        assert configuracao.login_subtitulo == (
            "Aulas em vídeo, materiais de apoio e acompanhamento do seu "
            "progresso, tudo em um só lugar."
        )
        assert configuracao.home_titulo == (
            "Aprenda no seu ritmo, com quem entende do assunto"
        )
        assert configuracao.home_subtitulo == (
            "Módulos, arquivos e kits para você evoluir na carreira."
        )
        assert configuracao.rodape_descricao == (
            "Cursos online com aulas em vídeo, materiais de apoio e "
            "acompanhamento do seu progresso."
        )
        assert configuracao.email_contato == "contato@mjcursos.com.br"
        assert configuracao.rodape_direitos == "Todos os direitos reservados."

    @pytest.mark.parametrize("cor", ["#4c1d95", "#A1B2C3"])
    def test_aceita_cor_hexadecimal(self, cor):
        configuracao = ConfiguracaoSistema.carregar()
        configuracao.cor_primaria = cor

        configuracao.full_clean()

    @pytest.mark.parametrize(
        "cor", ["red", "#12345", "#123456; }</style>", "#123456\n"]
    )
    def test_rejeita_cor_fora_do_formato(self, cor):
        configuracao = ConfiguracaoSistema.carregar()
        configuracao.cor_primaria = cor

        with pytest.raises(ValidationError) as erro:
            configuracao.full_clean()
        assert "cor_primaria" in erro.value.message_dict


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


@pytest.mark.django_db(transaction=True)
class TestMigracaoNomeSistemaOmiva:
    ANTES = [("core", "0007_configuracaoconteudos")]
    DEPOIS = [("core", "0008_nome_sistema_omiva")]

    @pytest.mark.parametrize(
        ("nome_antes", "nome_depois"),
        [("MJ Cursos", "Omiva"), ("Escola Nova", "Escola Nova")],
    )
    def test_so_troca_o_nome_padrao_antigo(self, migrar, nome_antes, nome_depois):
        apps = migrar(self.ANTES)
        apps.get_model("core", "ConfiguracaoSistema").objects.update_or_create(
            pk=1, defaults={"nome_sistema": nome_antes}
        )

        apps = migrar(self.DEPOIS)

        configuracao = apps.get_model("core", "ConfiguracaoSistema").objects.get(pk=1)
        assert configuracao.nome_sistema == nome_depois
