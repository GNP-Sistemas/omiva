from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.views import View

from gnp_lms.core.configuracoes import abas
from gnp_lms.core.mixins import MENSAGEM_FORM_INVALIDO


class ConfiguracoesView(UserPassesTestMixin, View):
    """Painel de configurações do sistema, uma aba por grupo registrado em
    core/configuracoes.py. Cada aba é um formulário próprio: o POST salva só
    a aba enviada e as outras não mudam."""

    template_name = "core/configuracoes.html"

    def test_func(self):
        return self.request.user.is_superuser

    def get(self, request):
        return self._renderizar(request.GET.get("aba"))

    def post(self, request):
        aba = next((a for a in abas() if a.slug == request.POST.get("aba")), None)
        if aba is None:
            raise Http404
        form = aba.criar_form(request.POST)
        if not form.is_valid():
            messages.error(request, MENSAGEM_FORM_INVALIDO)
            return self._renderizar(aba.slug, form)
        with transaction.atomic():
            aba.salvar(form, request.user)
        messages.success(
            request, f'Configurações de "{aba.titulo}" salvas com sucesso.'
        )
        return redirect(f"{reverse('core:configuracoes')}?aba={aba.slug}")

    def _renderizar(self, slug_ativa, form_enviado=None):
        lista = abas()
        if slug_ativa not in {aba.slug for aba in lista}:
            slug_ativa = lista[0].slug
        contexto_abas = [
            {
                "aba": aba,
                "form": form_enviado
                if aba.slug == slug_ativa and form_enviado is not None
                else aba.criar_form(),
                "ativa": aba.slug == slug_ativa,
            }
            for aba in lista
        ]
        return render(self.request, self.template_name, {"abas": contexto_abas})
