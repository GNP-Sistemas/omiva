import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db import transaction
from django.http import Http404
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from gnp_lms.core.configuracoes import abas
from gnp_lms.core.mixins import MENSAGEM_FORM_INVALIDO

logger = logging.getLogger(__name__)

# Um relatório de CSP tem poucas centenas de bytes; acima disso é lixo.
TAMANHO_MAXIMO_RELATORIO_CSP = 8 * 1024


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
        messages.success(request, f"Configurações de {aba.titulo.lower()} atualizadas.")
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


def _violacoes_csp(dados):
    """Extrai as violações dos dois formatos que os navegadores enviam:
    application/csp-report ({"csp-report": {...}}, via report-uri) e
    application/reports+json (lista de {"type": "csp-violation", "body": {...}},
    da Reporting API). Devolve dicts com chaves no formato do segundo."""
    if isinstance(dados, dict) and isinstance(dados.get("csp-report"), dict):
        antigo = dados["csp-report"]
        return [
            {
                "documentURL": antigo.get("document-uri"),
                "effectiveDirective": antigo.get("effective-directive")
                or antigo.get("violated-directive"),
                "blockedURL": antigo.get("blocked-uri"),
            }
        ]
    if isinstance(dados, list):
        return [
            relatorio["body"]
            for relatorio in dados
            if isinstance(relatorio, dict)
            and relatorio.get("type") == "csp-violation"
            and isinstance(relatorio.get("body"), dict)
        ]
    return []


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", block=True)
def csp_relatorio(request):
    """Recebe as violações de CSP que o navegador relata (report-uri da
    política em config/settings/base.py) e registra cada uma no log. Durante o
    rollout em Report-Only, é por aqui que se descobre o que a política
    bloquearia (issue #157)."""
    if len(request.body) > TAMANHO_MAXIMO_RELATORIO_CSP:
        return HttpResponse(status=413)
    try:
        dados = json.loads(request.body)
    except ValueError:
        return HttpResponseBadRequest()
    for violacao in _violacoes_csp(dados):
        logger.warning(
            "Violação de CSP: diretiva=%s bloqueado=%s página=%s",
            violacao.get("effectiveDirective"),
            violacao.get("blockedURL"),
            violacao.get("documentURL"),
        )
    return HttpResponse(status=204)
