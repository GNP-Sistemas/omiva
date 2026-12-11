from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include
from django.urls import path
from django.views import defaults as default_views
from django.views.generic import RedirectView

from omiva.core.views import csp_relatorio
from omiva.usuarios.urls_perfil import ROTAS_ANTIGAS_CONTAS

urlpatterns = [
    path("", include("omiva.paginas.urls")),
    # Django Admin, use {% url 'admin:index' %}
    path(settings.ADMIN_URL, admin.site.urls),
    # User management
    path("usuarios/", include("omiva.usuarios.urls")),
    *(
        path(
            f"contas/{antiga}",
            RedirectView.as_view(pattern_name=nome, query_string=True),
        )
        for antiga, nome in ROTAS_ANTIGAS_CONTAS.items()
    ),
    path("contas/", include("allauth.urls")),
    # Depois do allauth: reusa nomes de rota dele (ver usuarios/urls_perfil.py).
    path("meu-perfil/", include("omiva.usuarios.urls_perfil")),
    # Your stuff: custom urls includes go here
    path("produtos/", include("omiva.conteudos.urls_produtos")),
    # Área do produtor (#5): o painel (#11) em financeiro, cupons em vendas,
    # afiliados em afiliados, o resto em conteudos.
    path("produtor/cupons/", include("omiva.vendas.urls_produtor")),
    path("produtor/afiliados/", include("omiva.afiliados.urls_produtor")),
    # Os recebimentos saíram da área do produtor (#10): servem também ao
    # afiliado.
    path(
        "produtor/recebimentos/",
        RedirectView.as_view(pattern_name="recebimentos:recebimentos"),
    ),
    path("produtor/", include("omiva.usuarios.urls_produtor")),
    path("produtor/", include("omiva.financeiro.urls_produtor")),
    path("produtor/", include("omiva.conteudos.urls_produtor")),
    path("recebimentos/", include("omiva.financeiro.urls")),
    path("afiliados/", include("omiva.afiliados.urls")),
    # Link de divulgação do afiliado (#10): curto, para colar em qualquer lugar.
    path("a/", include("omiva.afiliados.urls_link")),
    path("conteudos/", include("omiva.conteudos.urls")),
    path(
        settings.MIDIA_PROTEGIDA_URL.lstrip("/"),
        include("omiva.conteudos.urls_midia_protegida"),
    ),
    path("vendas/", include("omiva.vendas.urls")),
    path("checkout/", include("omiva.vendas.urls_checkout")),
    path("pagamentos/", include("omiva.pagamentos.urls")),
    path("sistema/", include("omiva.core.urls")),
    # Painel da equipe (#11).
    path("equipe/", include("omiva.core.urls_equipe")),
    path(settings.CSP_URL_RELATORIO.lstrip("/"), csp_relatorio, name="csp_relatorio"),
    # Media files
    *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT),
]


if settings.DEBUG:
    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
            *urlpatterns,
        ]
