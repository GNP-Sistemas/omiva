from __future__ import annotations

import pytest
from django.urls import reverse

from gnp_lms.core.context_processors import sistema
from gnp_lms.core.models import ConfiguracaoSistema

pytestmark = pytest.mark.django_db


def test_carrega_a_configuracao_com_uma_unica_consulta(rf, django_assert_num_queries):
    ConfiguracaoSistema.carregar()

    with django_assert_num_queries(1):
        contexto = sistema(rf.get("/"))

    assert contexto["sistema"].pk == 1


def test_paginas_renderizam_os_defaults(client):
    home = client.get(reverse("paginas:home")).content.decode()
    login = client.get(reverse("account_login")).content.decode()

    assert "--brand-color: #4c1d95;" in home
    assert "Aprenda no seu ritmo, com quem entende do assunto" in home
    assert "Módulos, arquivos e kits para você evoluir na carreira." in home
    assert (
        "Cursos online com aulas em vídeo, materiais de apoio e acompanhamento "
        "do seu progresso." in home
    )
    assert 'href="mailto:contato@mjcursos.com.br"' in home
    assert "Todos os direitos reservados." in home
    assert "Conhecimento prático para você se destacar na carreira." in login
    assert "--brand-color: #4c1d95;" in login
