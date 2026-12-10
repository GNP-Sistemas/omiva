from django import forms
from django.contrib import admin
from django.contrib import messages
from django.contrib.admin import helpers
from django.core.exceptions import ValidationError
from django.template.response import TemplateResponse

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.models import Progresso
from omiva.conteudos.models import Video
from omiva.conteudos.tasks import gerar_hls_video
from omiva.usuarios import suspensoes


class SuspenderProdutoForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo da suspensão",
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=(
            "Fica registrado e vai no e-mail ao produtor. Quem já comprou "
            "mantém o acesso."
        ),
    )


class ModuloInline(admin.TabularInline):
    model = Modulo
    fields = ["nome", "ordem"]
    extra = 0
    show_change_link = True


class ArquivoInline(admin.TabularInline):
    model = Arquivo
    fields = ["nome", "arquivo_url", "aula"]
    extra = 0

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # Só as aulas do produto aberto (o model também valida).
        if db_field.name == "aula":
            produto_id = request.resolver_match.kwargs.get("object_id")
            kwargs["queryset"] = Aula.objects.filter(
                modulo__produto_id=produto_id
            ).select_related("modulo")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(Produto)
class ProdutoAdmin(admin.ModelAdmin):
    list_display = [
        "nome",
        "tipo",
        "produtor",
        "preco",
        "publicado",
        "em_alta",
        "suspenso",
        "data_atualizacao",
    ]
    list_filter = ["tipo", "publicado", "em_alta", "suspenso"]
    search_fields = [
        "nome",
        "produtor__usuario__nome_completo",
        "produtor__usuario__email",
    ]
    autocomplete_fields = ["produtor"]
    readonly_fields = ["slug", "suspenso", "motivo_suspensao", "suspenso_em"]
    fieldsets = [
        (None, {"fields": ["produtor", "tipo", "nome", "slug", "descricao", "foto"]}),
        ("Venda", {"fields": ["preco", "publicado", "em_alta"]}),
        (
            "Suspensão",
            {
                "fields": ["suspenso", "motivo_suspensao", "suspenso_em"],
                "description": 'Use as ações "Suspender" e "Reativar" da lista.',
            },
        ),
    ]
    inlines = [ModuloInline, ArquivoInline]
    ordering = ["-data_atualizacao"]
    actions = ["suspender", "reativar"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("produtor__usuario")

    def get_readonly_fields(self, request, obj=None):
        # O tipo não muda depois de criado (Produto.clean).
        if obj is not None:
            return [*self.readonly_fields, "tipo"]
        return self.readonly_fields

    def has_suspender_permission(self, request):
        return request.user.has_perm("conteudos.suspender_produto")

    def _aplicar(self, request, produtos, acao, *args):
        """Passa cada produto por usuarios.suspensoes (registro e e-mail).
        Devolve quantos deram certo; os recusados viram aviso."""
        feitos = 0
        for produto in produtos:
            try:
                acao(produto, *args, por=request.user)
            except ValidationError as erro:
                self.message_user(
                    request, f"{produto}: {' '.join(erro.messages)}", messages.WARNING
                )
            else:
                feitos += 1
        return feitos

    @admin.action(
        description="Suspender os produtos selecionados", permissions=["suspender"]
    )
    def suspender(self, request, queryset):
        """Pede o motivo numa página intermediária antes de suspender."""
        form = SuspenderProdutoForm(request.POST if "aplicar" in request.POST else None)
        if form.is_bound and form.is_valid():
            feitos = self._aplicar(
                request,
                queryset.filter(suspenso=False),
                suspensoes.suspender_produto,
                form.cleaned_data["motivo"],
            )
            self.message_user(
                request, f"{feitos} produto(s) suspenso(s).", messages.SUCCESS
            )
            return None
        return TemplateResponse(
            request,
            "admin/conteudos/produto/suspender.html",
            {
                **self.admin_site.each_context(request),
                "title": "Suspender produtos",
                "opts": self.model._meta,
                "produtos": queryset,
                "form": form,
                "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            },
        )

    @admin.action(
        description="Reativar os produtos selecionados", permissions=["suspender"]
    )
    def reativar(self, request, queryset):
        feitos = self._aplicar(
            request, queryset.filter(suspenso=True), suspensoes.reativar_produto
        )
        self.message_user(
            request, f"{feitos} produto(s) reativado(s).", messages.SUCCESS
        )


class AulaInline(admin.TabularInline):
    model = Aula
    fields = ["nome", "ordem"]
    extra = 0
    show_change_link = True


@admin.register(Modulo)
class ModuloAdmin(admin.ModelAdmin):
    list_display = ["nome", "produto", "ordem", "data_atualizacao"]
    search_fields = ["nome", "produto__nome"]
    autocomplete_fields = ["produto"]
    ordering = ["produto", "ordem", "pk"]
    inlines = [AulaInline]


class VideoInline(admin.StackedInline):
    model = Video
    fields = ["nome", "video_url", "status_hls", "duracao_segundos"]
    readonly_fields = ["status_hls", "duracao_segundos"]
    extra = 0
    max_num = 1


@admin.register(Aula)
class AulaAdmin(admin.ModelAdmin):
    list_display = ["nome", "modulo", "ordem", "data_atualizacao"]
    search_fields = ["nome", "modulo__nome", "modulo__produto__nome"]
    autocomplete_fields = ["modulo"]
    ordering = ["modulo__produto", "modulo__ordem", "ordem", "pk"]
    inlines = [VideoInline]


@admin.register(Arquivo)
class ArquivoAdmin(admin.ModelAdmin):
    list_display = ["nome", "produto", "aula", "data_atualizacao"]
    search_fields = ["nome", "produto__nome"]
    autocomplete_fields = ["produto", "aula"]
    ordering = ["-data_atualizacao"]


@admin.register(Video)
class VideoAdmin(admin.ModelAdmin):
    list_display = [
        "nome",
        "aula",
        "status_hls",
        "data_criacao",
        "data_atualizacao",
    ]
    list_filter = ["status_hls"]
    readonly_fields = ["status_hls", "duracao_segundos"]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]
    actions = ["reprocessar_hls"]

    @admin.action(description="Gerar o HLS de novo")
    def reprocessar_hls(self, request, queryset):
        for video in queryset.exclude(video_url=""):
            gerar_hls_video.delay(video.pk)
        self.message_user(request, f"{queryset.count()} vídeo(s) enfileirado(s).")


@admin.register(ProdutoUsuario)
class ProdutoUsuarioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "produto", "data_criacao"]
    search_fields = ["usuario__nome_completo", "usuario__email", "produto__nome"]
    autocomplete_fields = ["usuario", "produto"]
    ordering = ["-data_criacao"]


@admin.register(Progresso)
class ProgressoAdmin(admin.ModelAdmin):
    list_display = [
        "usuario",
        "aula",
        "percentual",
        "concluido",
        "data_atualizacao",
        "data_conclusao",
    ]
    list_filter = ["concluido"]
    search_fields = ["usuario__nome_completo", "aula__nome"]
    ordering = ["data_atualizacao"]
