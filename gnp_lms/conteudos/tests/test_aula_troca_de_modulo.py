"""Issue #202: o módulo de uma aula não pode ser trocado depois de criada —
o acesso à aula (AulaUsuario) é concedido e revogado pelo módulo dela."""

from __future__ import annotations

import pytest
from django.contrib.admin.sites import site
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from gnp_lms.conteudos.forms import AulaForm
from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.tests.factories import AulaFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory

pytestmark = pytest.mark.django_db


class TestModel:
    def test_save_trocando_o_modulo_levanta_erro(self):
        aula = AulaFactory()
        modulo_original_id = aula.modulo_id
        aula.modulo = ModuloFactory()

        with pytest.raises(ValidationError) as erro:
            aula.save()

        assert "modulo" in erro.value.message_dict
        assert Aula.objects.get(pk=aula.pk).modulo_id == modulo_original_id

    def test_save_sem_trocar_o_modulo_funciona(self):
        aula = AulaFactory()
        aula.nome = "Outro nome"

        aula.save()

        assert Aula.objects.get(pk=aula.pk).nome == "Outro nome"

    def test_update_fields_sem_modulo_nao_confere(self, django_assert_num_queries):
        aula = AulaFactory()
        aula.nome = "Outro nome"

        with django_assert_num_queries(1):
            aula.save(update_fields=["nome"])

    def test_criacao_aceita_qualquer_modulo(self):
        modulo = ModuloFactory()

        aula = AulaFactory(modulo=modulo)

        assert aula.modulo == modulo


class TestForm:
    def test_criacao_permite_escolher_o_modulo(self):
        assert not AulaForm().fields["modulo"].disabled

    def test_edicao_ignora_o_modulo_enviado(self):
        aula = AulaFactory()
        form = AulaForm(
            data={
                "modulo": ModuloFactory().pk,
                "nome": aula.nome,
                "descricao": aula.descricao,
            },
            instance=aula,
        )

        assert form.is_valid(), form.errors
        assert form.save().modulo_id == aula.modulo_id


class TestAdmin:
    def _readonly(self, obj):
        request = RequestFactory().get("/")
        return site._registry[Aula].get_readonly_fields(request, obj)  # noqa: SLF001

    def test_modulo_somente_leitura_na_edicao(self):
        assert "modulo" in self._readonly(AulaFactory())

    def test_modulo_editavel_na_criacao(self):
        assert "modulo" not in self._readonly(None)
