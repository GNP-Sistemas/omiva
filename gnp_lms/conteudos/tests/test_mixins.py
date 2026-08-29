from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.http import HttpResponse
from django.views.generic import DetailView

from gnp_lms.conteudos.mixins import ArquivoUsuarioLiberadoMixin
from gnp_lms.conteudos.mixins import ModuloUsuarioLiberadoMixin
from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ArquivoUsuarioFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import ModuloUsuarioFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


class _ArquivoDetailView(ArquivoUsuarioLiberadoMixin, DetailView):
    """View mínima usada só para exercitar o mixin sem depender de template."""

    model = Arquivo

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return HttpResponse(status=200)


class _ModuloUsuarioDetailView(ModuloUsuarioLiberadoMixin, DetailView):
    """View mínima usada só para exercitar o mixin sem depender de template.

    Espelha ModuloUsuarioDetalharView (model=ModuloUsuario, .modulo via FK),
    que ainda não possui template/rota associados.
    """

    model = ModuloUsuario

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return HttpResponse(status=200)


class TestArquivoUsuarioLiberadoMixin:
    def test_anonymous_user_recebe_404(self, rf):
        arquivo = ArquivoFactory()
        request = rf.get("/fake-url/")
        request.user = AnonymousUser()

        with pytest.raises(Http404):
            _ArquivoDetailView.as_view()(request, pk=arquivo.pk)

    def test_usuario_sem_posse_e_bloqueado(self, rf):
        arquivo = ArquivoFactory()
        request = rf.get("/fake-url/")
        request.user = UsuarioFactory()

        with pytest.raises(PermissionDenied):
            _ArquivoDetailView.as_view()(request, pk=arquivo.pk)

    def test_usuario_com_posse_acessa(self, rf):
        arquivo_usuario = ArquivoUsuarioFactory()
        request = rf.get("/fake-url/")
        request.user = arquivo_usuario.usuario

        response = _ArquivoDetailView.as_view()(
            request, pk=arquivo_usuario.arquivo.pk
        )

        assert response.status_code == 200

    def test_posse_de_outro_arquivo_nao_libera_acesso(self, rf):
        posse_de_outro_arquivo = ArquivoUsuarioFactory()
        arquivo_sem_posse = ArquivoFactory()
        request = rf.get("/fake-url/")
        request.user = posse_de_outro_arquivo.usuario

        with pytest.raises(PermissionDenied):
            _ArquivoDetailView.as_view()(request, pk=arquivo_sem_posse.pk)

    def test_superuser_acessa_mesmo_sem_registro_de_posse(self, rf):
        arquivo = ArquivoFactory()
        request = rf.get("/fake-url/")
        request.user = UsuarioFactory(is_superuser=True)

        response = _ArquivoDetailView.as_view()(request, pk=arquivo.pk)

        assert response.status_code == 200


class TestModuloUsuarioLiberadoMixin:
    def test_anonymous_user_recebe_404(self, rf):
        modulo_usuario = ModuloUsuarioFactory()
        request = rf.get("/fake-url/")
        request.user = AnonymousUser()

        with pytest.raises(Http404):
            _ModuloUsuarioDetailView.as_view()(request, pk=modulo_usuario.pk)

    def test_usuario_sem_posse_e_bloqueado(self, rf):
        modulo_usuario_de_outro_usuario = ModuloUsuarioFactory()
        request = rf.get("/fake-url/")
        request.user = UsuarioFactory()

        with pytest.raises(PermissionDenied):
            _ModuloUsuarioDetailView.as_view()(
                request, pk=modulo_usuario_de_outro_usuario.pk
            )

    def test_usuario_com_posse_acessa(self, rf):
        modulo_usuario = ModuloUsuarioFactory()
        request = rf.get("/fake-url/")
        request.user = modulo_usuario.usuario

        response = _ModuloUsuarioDetailView.as_view()(request, pk=modulo_usuario.pk)

        assert response.status_code == 200

    def test_posse_de_outro_modulo_nao_libera_acesso(self, rf):
        posse_de_outro_modulo = ModuloUsuarioFactory()
        modulo_sem_posse = ModuloFactory()
        outro_registro_sem_posse = ModuloUsuarioFactory(modulo=modulo_sem_posse)
        request = rf.get("/fake-url/")
        request.user = posse_de_outro_modulo.usuario

        with pytest.raises(PermissionDenied):
            _ModuloUsuarioDetailView.as_view()(
                request, pk=outro_registro_sem_posse.pk
            )

    def test_superuser_acessa_mesmo_sem_registro_de_posse(self, rf):
        modulo_usuario = ModuloUsuarioFactory()
        request = rf.get("/fake-url/")
        request.user = UsuarioFactory(is_superuser=True)

        response = _ModuloUsuarioDetailView.as_view()(request, pk=modulo_usuario.pk)

        assert response.status_code == 200
