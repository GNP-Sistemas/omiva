from __future__ import annotations

from typing import TYPE_CHECKING

import importlib
import types

import django_ratelimit.core
import pytest
from django.apps import apps
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from omiva.usuarios.tests.factories import UsuarioFactory

if TYPE_CHECKING:
    from omiva.usuarios.models import Usuario


@pytest.fixture(autouse=True)
def _media_storage(settings, tmpdir) -> None:
    settings.MEDIA_ROOT = tmpdir.strpath
    settings.MIDIA_PROTEGIDA_ROOT = tmpdir.join("midia_protegida").strpath


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker) -> None:
    """Recria a agenda do beat que as migrations gravam (pagamentos 0002 e
    conteudos 0003). O flush no fim de um teste `transaction=True` apaga
    essas linhas, e com `--reuse-db` as migrations não rodam de novo na
    execução seguinte (#236). Num banco novo as linhas já existem e o
    `get_or_create` das migrations não muda nada."""
    with django_db_blocker.unblock():
        for migration in (
            "omiva.pagamentos.migrations.0002_agendar_tarefas",
            "omiva.conteudos.migrations.0003_agendar_limpeza_de_envios",
        ):
            importlib.import_module(migration).agendar(apps, None)


# Provedor registrado nos testes enquanto GATEWAYS não tem adaptador real
# (#6/#8). Quem precisa do gateway faz patch de `obter_gateway`; se algum
# teste esquecer, a classe abaixo falha alto em vez de cobrar de verdade.
PROVEDOR_TESTE = "teste"


class GatewaySemPatch:
    def __init__(self):
        msg = "Teste chamou o gateway sem fazer patch de obter_gateway."
        raise AssertionError(msg)


@pytest.fixture(autouse=True)
def _gateway_de_teste(settings, monkeypatch) -> None:
    from omiva.pagamentos import gateways

    monkeypatch.setitem(
        gateways.GATEWAYS, PROVEDOR_TESTE, "omiva.conftest.GatewaySemPatch"
    )
    settings.PAGAMENTOS_GATEWAY_PADRAO = PROVEDOR_TESTE


@pytest.fixture
def user(db) -> Usuario:
    return UsuarioFactory.create()


@pytest.fixture
def ratelimit_ligado(settings, monkeypatch) -> None:
    """Liga o rate limit (desligado em config/settings/test.py) com o cache
    limpo e o relógio do django-ratelimit parado.

    A janela dele é fixa e vira num segundo que depende da chave
    (django_ratelimit.core._get_window); sem o relógio parado, as requisições
    de um teste podem cruzar essa virada e o contador zera no meio (#230).
    Só o `time` visto por django_ratelimit.core é trocado, não o global.
    """
    settings.RATELIMIT_ENABLE = True
    cache.clear()
    agora = django_ratelimit.core.time.time()
    monkeypatch.setattr(
        django_ratelimit.core, "time", types.SimpleNamespace(time=lambda: agora)
    )


@pytest.fixture
def migrar():
    """Migra o banco de teste para `alvo` (lista de (app, migration)) e devolve
    os apps daquele estado. No fim do teste volta às últimas migrations: sem
    isso, os testes `transaction=True` seguintes rodam com o schema antigo e
    quebram assim que uma migration nova muda uma tabela (#248)."""

    def _migrar(alvo):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(alvo)
        return executor.loader.project_state(alvo).apps

    yield _migrar
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())
