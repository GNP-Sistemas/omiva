from allauth.account.decorators import secure_admin_login
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import admin as auth_admin
from django.utils.translation import gettext_lazy as _

from .forms import UsuarioAdminChangeForm
from .forms import UsuarioAdminCreationForm
from .models import DadosCadastrais
from .models import Produtor
from .models import SocioAdministrador
from .models import Suspensao
from .models import Usuario

if settings.DJANGO_ADMIN_FORCE_ALLAUTH:
    # Force the `admin` sign in process to go through the `django-allauth` workflow:
    # https://docs.allauth.org/en/latest/common/admin.html#admin
    admin.autodiscover()
    admin.site.login = secure_admin_login(admin.site.login)  # type: ignore[method-assign]


@admin.register(Usuario)
class UsuarioAdmin(auth_admin.UserAdmin):
    form = UsuarioAdminChangeForm
    add_form = UsuarioAdminCreationForm
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (_("Informação Pessoal"), {"fields": ("nome_completo",)}),
        (
            _("Permissões"),
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        (_("Datas importantes"), {"fields": ("last_login", "date_joined")}),
    )
    list_display = ["email", "nome_completo", "is_active", "is_superuser"]
    search_fields = ["nome_completo", "email"]
    ordering = ["id"]
    # Suspender e reativar só pelo painel da equipe (usuarios.suspensoes),
    # com motivo, registro e e-mail.
    readonly_fields = ["is_active"]
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2"),
            },
        ),
    )


class SocioAdministradorInline(admin.StackedInline):
    model = SocioAdministrador
    extra = 0


@admin.register(DadosCadastrais)
class DadosCadastraisAdmin(admin.ModelAdmin):
    list_display = ["usuario", "tipo_pessoa", "__str__", "data_criacao"]
    list_filter = ["tipo_pessoa"]
    search_fields = [
        "usuario__email",
        "usuario__nome_completo",
        "razao_social",
        "documento",
    ]
    raw_id_fields = ["usuario"]
    inlines = [SocioAdministradorInline]


@admin.register(Produtor)
class ProdutorAdmin(admin.ModelAdmin):
    list_display = ["usuario", "suspenso", "data_criacao"]
    list_filter = ["suspenso"]
    search_fields = ["usuario__email", "usuario__nome_completo"]
    raw_id_fields = ["usuario"]
    # Suspender e reativar só pelo painel da equipe (/equipe/produtores/).
    readonly_fields = ["suspenso", "motivo_suspensao", "suspenso_em"]


@admin.register(Suspensao)
class SuspensaoAdmin(admin.ModelAdmin):
    """Registro de auditoria: só leitura."""

    list_display = ["data_criacao", "acao", "alvo", "usuario", "produto", "por"]
    list_filter = ["acao", "alvo"]
    search_fields = [
        "usuario__email",
        "usuario__nome_completo",
        "produto__nome",
        "motivo",
    ]
    list_select_related = ["usuario", "produto", "por"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
