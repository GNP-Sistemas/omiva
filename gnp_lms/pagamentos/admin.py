from django.contrib import admin

from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento


class PagamentoEventoInline(admin.TabularInline):
    model = PagamentoEvento
    extra = 0
    readonly_fields = ["tipo_evento", "payload", "data_criacao"]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Pagamento)
class PagamentoAdmin(admin.ModelAdmin):
    list_display = ["id", "pedido", "provedor", "status", "valor", "data_criacao"]
    list_filter = ["provedor", "status"]
    search_fields = ["pedido__id", "id_externo"]
    ordering = ["-data_criacao"]
    inlines = [PagamentoEventoInline]


@admin.register(PagamentoEvento)
class PagamentoEventoAdmin(admin.ModelAdmin):
    list_display = ["pagamento", "tipo_evento", "data_criacao"]
    search_fields = ["pagamento__id", "tipo_evento"]
    ordering = ["-data_criacao"]
