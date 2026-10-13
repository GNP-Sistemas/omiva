from django.contrib import admin

from gnp_lms.core.models import ConfiguracaoConteudos
from gnp_lms.core.models import ConfiguracaoVendas


class ConfiguracaoSingletonAdmin(admin.ModelAdmin):
    """Admin de um ConfiguracaoSingleton: a lista leva direto ao único
    registro, que não pode ser apagado nem duplicado."""

    def has_add_permission(self, request):
        return not self.model.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        configuracao = self.model.carregar()
        return self.change_view(
            request, str(configuracao.pk), extra_context=extra_context
        )


@admin.register(ConfiguracaoVendas)
class ConfiguracaoVendasAdmin(ConfiguracaoSingletonAdmin):
    pass


@admin.register(ConfiguracaoConteudos)
class ConfiguracaoConteudosAdmin(ConfiguracaoSingletonAdmin):
    pass
