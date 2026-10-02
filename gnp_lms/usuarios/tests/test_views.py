from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.contrib import messages
from django.contrib.messages import get_messages
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpRequest
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from gnp_lms.usuarios.forms import UsuarioAdminChangeForm
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.usuarios.views import UsuarioRedirectView
from gnp_lms.usuarios.views import UsuarioUpdateView
from gnp_lms.usuarios.views import usuario_detail_view

if TYPE_CHECKING:
    from django.test import RequestFactory

    from gnp_lms.usuarios.models import Usuario

pytestmark = pytest.mark.django_db


class TestUsuarioUpdateView:
    """
    TODO:
        extracting view initialization code as class-scoped fixture
        would be great if only pytest-django supported non-function-scoped
        fixture db access -- this is a work-in-progress for now:
        https://github.com/pytest-dev/pytest-django/pull/258
    """

    def dummy_get_response(self, request: HttpRequest):
        return None

    def test_get_success_url(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request
        assert view.get_success_url() == f"/usuarios/{user.pk}/"

    def test_get_object(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request

        assert view.get_object() == user

    def test_form_valid(self, user: Usuario, rf: RequestFactory):
        view = UsuarioUpdateView()
        request = rf.get("/fake-url/")

        # Add the session/message middleware to the request
        SessionMiddleware(self.dummy_get_response).process_request(request)
        MessageMiddleware(self.dummy_get_response).process_request(request)
        request.user = user

        view.request = request

        # Initialize the form
        form = UsuarioAdminChangeForm()
        form.cleaned_data = {}
        form.instance = user
        view.form_valid(form)

        messages_sent = [m.message for m in messages.get_messages(request)]
        assert messages_sent == [_("Perfil atualizado com sucesso.")]

    def test_post_valido_mostra_toast_de_sucesso(self, user: Usuario, client):
        client.force_login(user)
        response = client.post(reverse("usuarios:update"), {"nome": "Novo Nome"})

        assert response.status_code == HTTPStatus.FOUND
        msgs = [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]
        assert msgs == [("success", "Perfil atualizado com sucesso.")]

    def test_post_invalido_mostra_toast_de_erro(self, user: Usuario, client):
        client.force_login(user)
        response = client.post(reverse("usuarios:update"), {"nome": "x" * 256})

        assert response.status_code == HTTPStatus.OK
        msgs = [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]
        assert msgs == [("danger", "Corrija os erros indicados no formulário.")]


class TestUsuarioRedirectView:
    def test_get_redirect_url(self, user: Usuario, rf: RequestFactory):
        view = UsuarioRedirectView()
        request = rf.get("/fake-url")
        request.user = user

        view.request = request
        assert view.get_redirect_url() == f"/usuarios/{user.pk}/"


class TestUsuarioDetailView:
    def test_authenticated(self, user: Usuario, rf: RequestFactory):
        request = rf.get("/fake-url/")
        request.user = UsuarioFactory.create()
        response = usuario_detail_view(request, pk=user.pk)

        assert response.status_code == HTTPStatus.OK

    def test_not_authenticated(self, user: Usuario, rf: RequestFactory):
        request = rf.get("/fake-url/")
        request.user = AnonymousUser()
        response = usuario_detail_view(request, pk=user.pk)
        login_url = reverse(settings.LOGIN_URL)

        assert isinstance(response, HttpResponseRedirect)
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{login_url}?next=/fake-url/"
