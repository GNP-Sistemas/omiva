from __future__ import annotations

from django.conf import settings

from config.celery_app import app
from config.celery_app import debug_task


def test_app_le_configuracao_do_settings_com_prefixo_celery():
    assert app.main == "gnp_lms"
    assert app.conf.broker_url == settings.CELERY_BROKER_URL
    assert app.conf.task_always_eager is True


def test_debug_task_roda_de_forma_sincrona_nos_testes():
    resultado = debug_task.delay()

    assert resultado.successful()
    assert resultado.get().startswith("Request:")
