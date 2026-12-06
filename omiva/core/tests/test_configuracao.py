from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from omiva.core.models import ConfiguracaoConteudos
from omiva.core.models import ConfiguracaoSistema
from omiva.core.models import ConfiguracaoVendas
from omiva.core.models import extensoes_da_lista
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
            "Módulos e arquivos para você evoluir na carreira."
        )
        assert configuracao.rodape_descricao == (
            "Cursos online com aulas em vídeo, materiais de apoio e "
            "acompanhamento do seu progresso."
        )
        assert configuracao.email_contato == "contato@omiva.com.br"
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
        assert configuracao.pedido_prazo_pagamento_horas == 24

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
                "pedido_prazo_pagamento_horas": 48,
                "preco_minimo_produto": "7.50",
                "primeiro_acesso_validade_dias": 7,
            },
        )

        configuracao = ConfiguracaoVendas.carregar()
        assert configuracao.preco_minimo_produto == Decimal("7.50")
        assert configuracao.cupom_reserva_checkout_minutos == 15
        assert configuracao.cupom_reserva_pendente_horas == 72
        assert configuracao.pedido_prazo_pagamento_horas == 48

    def test_rejeita_prazo_de_pagamento_zerado(self, admin):
        response = admin.post(
            reverse("admin:core_configuracaovendas_changelist"),
            {
                "cupom_reserva_checkout_minutos": 30,
                "cupom_reserva_pendente_horas": 24,
                "pedido_prazo_pagamento_horas": 0,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert (
            "pedido_prazo_pagamento_horas" in response.context["adminform"].form.errors
        )
        assert ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas == 24

    def test_nao_permite_adicionar_outro_nem_apagar(self, admin):
        configuracao = ConfiguracaoVendas.carregar()

        adicionar = admin.get(reverse("admin:core_configuracaovendas_add"))
        apagar = admin.get(
            reverse("admin:core_configuracaovendas_delete", args=[configuracao.pk])
        )

        assert adicionar.status_code == HTTPStatus.FORBIDDEN
        assert apagar.status_code == HTTPStatus.FORBIDDEN


class TestConfiguracaoConteudosLimites:
    """Limites de upload da área do produtor (#5), ajustáveis no painel."""

    def test_defaults(self):
        configuracao = ConfiguracaoConteudos.carregar()

        assert configuracao.video_tamanho_maximo_mb == 4096
        assert configuracao.arquivo_tamanho_maximo_mb == 500
        assert configuracao.capa_tamanho_maximo_mb == 5
        assert extensoes_da_lista(configuracao.video_extensoes) == [
            "mp4",
            "mov",
            "mkv",
            "webm",
        ]

    def test_lista_de_extensoes_e_normalizada(self):
        assert extensoes_da_lista(" .MP4, mov,, .Mkv ") == ["mp4", "mov", "mkv"]

    @pytest.mark.parametrize("valor", ["", " , ", "mp4, ../x", "pdf;exe"])
    def test_rejeita_lista_vazia_ou_com_extensao_invalida(self, valor):
        configuracao = ConfiguracaoConteudos.carregar()
        configuracao.arquivo_extensoes = valor

        with pytest.raises(ValidationError):
            configuracao.full_clean()

    def test_preco_minimo_padrao_e_cinco_reais(self):
        assert ConfiguracaoVendas.carregar().preco_minimo_produto == Decimal("5.00")
