from django.contrib import admin

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import ArquivoUsuario
from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import AulaArquivo
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.models import PacoteArquivo
from gnp_lms.conteudos.models import PacoteModulo
from gnp_lms.conteudos.models import PacoteUsuario
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import ModuloArquivo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import Progresso
from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.tasks import gerar_hls_video


@admin.register(Arquivo)
class ArquivoAdmin(admin.ModelAdmin):
    list_display = [
        "nome",
        "arquivo_url",
        "preco",
        "disponivel_avulso",
        "data_criacao",
        "data_atualizacao",
    ]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]


@admin.register(Pacote)
class PacoteAdmin(admin.ModelAdmin):
    list_display = ["nome", "preco", "ativo", "data_criacao", "data_atualizacao"]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]
    prepopulated_fields = {"slug": ("nome",)}


@admin.register(PacoteModulo)
class PacoteModuloAdmin(admin.ModelAdmin):
    list_display = ["pacote", "modulo", "data_criacao"]
    search_fields = ["pacote__nome", "modulo__nome"]
    ordering = ["data_criacao"]


@admin.register(PacoteArquivo)
class PacoteArquivoAdmin(admin.ModelAdmin):
    list_display = ["pacote", "arquivo", "data_criacao"]
    search_fields = ["pacote__nome", "arquivo__nome"]
    ordering = ["data_criacao"]


@admin.register(PacoteUsuario)
class PacoteUsuarioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "pacote", "data_criacao"]
    search_fields = ["usuario__nome", "pacote__nome"]
    ordering = ["data_criacao"]


@admin.register(Modulo)
class ModuloAdmin(admin.ModelAdmin):
    list_display = ["nome", "preco", "data_criacao", "data_atualizacao"]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]


@admin.register(Aula)
class AulaAdmin(admin.ModelAdmin):
    list_display = ["nome", "modulo", "data_criacao", "data_atualizacao"]
    search_fields = ["nome"]
    ordering = ["data_atualizacao"]
    prepopulated_fields = {"slug": ("nome",)}

    def get_readonly_fields(self, request, obj=None):
        # O módulo não pode ser trocado depois de criada a aula (issue #202).
        readonly = super().get_readonly_fields(request, obj)
        return [*readonly, "modulo"] if obj else readonly


@admin.register(AulaArquivo)
class AulaArquivoAdmin(admin.ModelAdmin):
    list_display = ["aula", "arquivo", "data_criacao", "data_atualizacao"]
    search_fields = ["aula__nome", "arquivo__nome"]
    ordering = ["data_atualizacao"]


@admin.register(ModuloArquivo)
class ModuloArquivoAdmin(admin.ModelAdmin):
    list_display = ["modulo", "arquivo", "data_criacao", "data_atualizacao"]
    search_fields = ["modulo__nome", "arquivo__nome"]
    ordering = ["data_atualizacao"]


@admin.register(AulaUsuario)
class AulaUsuarioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "aula", "data_criacao", "data_atualizacao"]
    search_fields = ["usuario__nome", "aula__nome"]
    ordering = ["data_criacao"]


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


@admin.register(ModuloUsuario)
class ModuloUsuarioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "modulo", "data_criacao"]
    search_fields = ["usuario__nome", "modulo__nome"]
    ordering = ["data_criacao"]


@admin.register(ArquivoUsuario)
class ArquivoUsuarioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "arquivo", "data_criacao"]
    search_fields = ["usuario__nome", "arquivo__nome"]
    ordering = ["data_criacao"]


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
    search_fields = ["usuario__nome", "aula__nome"]
    ordering = ["data_atualizacao"]
