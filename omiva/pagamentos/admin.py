import logging
from decimal import Decimal

from django import forms
from django.contrib import admin
from django.contrib import messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.shortcuts import render

from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos import services
from omiva.pagamentos.gateways import EstornoFalhou
from omiva.pagamentos.models import Estorno
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.models import Reembolso

logger = logging.getLogger(__name__)


class PagamentoEventoInline(admin.TabularInline):
    model = PagamentoEvento
    extra = 0
    readonly_fields = ["origem", "tipo_evento", "payload", "data_criacao"]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class EstornoInline(admin.TabularInline):
    model = Estorno
    extra = 0
    readonly_fields = ["id_externo", "centavos", "total", "data_criacao"]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReembolsoInline(admin.StackedInline):
    """Pedido de reembolso do comprador, com o motivo (#9)."""

    model = Reembolso
    extra = 0
    readonly_fields = [
        "usuario",
        "motivo",
        "comentario",
        "centavos",
        "id_externo",
        "data_criacao",
    ]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EstornoParcialForm(forms.Form):
    valor = forms.DecimalField(
        label="Valor a estornar (R$)",
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )


@admin.register(Pagamento)
class PagamentoAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "pedido",
        "provedor",
        "meio",
        "parcelas",
        "status",
        "valor",
        "data_criacao",
    ]
    list_filter = ["provedor", "meio", "status"]
    search_fields = ["pedido__id", "id_externo", "id_transacao_externo"]
    ordering = ["-data_criacao"]
    inlines = [ReembolsoInline, EstornoInline, PagamentoEventoInline]
    actions = ["estornar_total", "estornar_parcial"]
    readonly_fields = [
        "pedido",
        "provedor",
        "status",
        "valor",
        "meio",
        "parcelas",
        "id_externo",
        "id_transacao_externo",
        "aprovado_em",
        "garantia_ate",
        "data_criacao",
        "data_atualizacao",
    ]

    def has_add_permission(self, request):
        return False

    def has_estornar_permission(self, request):
        """Permissão da action `estornar_total` (ver `allowed_permissions`):
        separada de change/delete para que só operadores explicitamente
        autorizados a mexer em dinheiro vejam a ação."""
        return request.user.has_perm("pagamentos.estornar_pagamento")

    @admin.action(
        description="Estornar totalmente os pagamentos selecionados",
        permissions=["estornar"],
    )
    def estornar_total(self, request, queryset):
        """Dispara o estorno total no provedor (ver
        services.solicitar_estorno_total). Ação irreversível, por isso passa
        por uma página de confirmação. O status do Pagamento não muda aqui:
        o webhook de estorno do provedor é a fonte da verdade.

        Fora do admin, só o comprador dispara um estorno: o reembolso dentro
        da garantia (services.solicitar_reembolso).
        """
        queryset = queryset.select_related("pedido__usuario").order_by("pk")
        estornaveis = [p for p in queryset if p.pode_ser_estornado]

        # Os que não podem ser estornados são explicados um a um (a mensagem
        # aparece na própria página de confirmação, ou na lista se não
        # sobrar nada a confirmar) e nunca chegam ao provedor.
        for pagamento in queryset:
            if not pagamento.pode_ser_estornado:
                self.message_user(
                    request, self._motivo_recusa(pagamento), messages.ERROR
                )
        if not estornaveis:
            return None

        if request.POST.get("confirmar") != "sim":
            return render(
                request,
                "admin/pagamentos/pagamento/estornar_total_confirmacao.html",
                {
                    **self.admin_site.each_context(request),
                    "title": "Confirmar estorno total",
                    "opts": self.model._meta,
                    "estornaveis": estornaveis,
                    "action_checkbox_name": ACTION_CHECKBOX_NAME,
                },
            )

        solicitados = 0
        for pagamento in estornaveis:
            try:
                # Revalida sob lock: o webhook de estorno pode ter chegado
                # entre a confirmação e o clique.
                refund_id = services.solicitar_estorno_total(
                    pagamento.pk, usuario_id=request.user.pk
                )
            except services.EstornoNaoPermitido as exc:
                self.message_user(request, str(exc), messages.ERROR)
                continue
            except EstornoFalhou:
                logger.error(
                    "Falha ao solicitar o estorno do pagamento #%s.",
                    pagamento.pk,
                    exc_info=True,
                )
                self.message_user(
                    request,
                    f"Pagamento #{pagamento.pk}: o provedor não aceitou o estorno. Tente novamente em "
                    "instantes ou verifique no painel do provedor.",
                    messages.ERROR,
                )
                continue
            self.log_change(
                request,
                pagamento,
                f"Estorno total solicitado ao provedor (refund {refund_id}).",
            )
            solicitados += 1

        if solicitados:
            self.message_user(
                request,
                f"Estorno solicitado para {solicitados} pagamento(s); o status será atualizado quando o "
                "provedor confirmar.",
                messages.SUCCESS,
            )
        return None

    @admin.action(
        description="Estornar parte do valor do pagamento selecionado",
        permissions=["estornar"],
    )
    def estornar_parcial(self, request, queryset):
        """Estorno de parte do valor, só pela staff (#9): o comprador sempre
        pede o total. Um pagamento por vez, com o valor numa página de
        confirmação. O webhook confirma o estorno e debita as partes; o
        pagamento continua aprovado."""
        if queryset.count() != 1:
            self.message_user(
                request,
                "Selecione um pagamento só para o estorno parcial.",
                messages.ERROR,
            )
            return None
        pagamento = queryset.select_related("pedido__usuario").get()
        if not pagamento.pode_ser_estornado:
            self.message_user(request, self._motivo_recusa(pagamento), messages.ERROR)
            return None
        restante = para_centavos(pagamento.valor) - financeiro.estornado_centavos(
            pagamento
        )

        form = EstornoParcialForm(
            request.POST if request.POST.get("confirmar") == "sim" else None
        )
        if form.is_valid():
            centavos = para_centavos(form.cleaned_data["valor"])
            try:
                refund_id = services.solicitar_estorno(
                    pagamento.pk, usuario_id=request.user.pk, centavos=centavos
                )
            except services.EstornoNaoPermitido as exc:
                self.message_user(request, str(exc), messages.ERROR)
                return None
            except EstornoFalhou:
                logger.error(
                    "Falha ao solicitar o estorno parcial do pagamento #%s.",
                    pagamento.pk,
                    exc_info=True,
                )
                self.message_user(
                    request,
                    f"Pagamento #{pagamento.pk}: o provedor não aceitou o estorno. "
                    "Tente novamente em instantes ou verifique no painel do provedor.",
                    messages.ERROR,
                )
                return None
            self.log_change(
                request,
                pagamento,
                f"Estorno parcial de R$ {form.cleaned_data['valor']} solicitado ao "
                f"provedor (refund {refund_id}).",
            )
            self.message_user(
                request,
                f"Estorno de R$ {form.cleaned_data['valor']} solicitado para o "
                f"pagamento #{pagamento.pk}; o saldo será atualizado quando o provedor "
                "confirmar.",
                messages.SUCCESS,
            )
            return None

        return render(
            request,
            "admin/pagamentos/pagamento/estornar_parcial_confirmacao.html",
            {
                **self.admin_site.each_context(request),
                "title": "Estorno parcial",
                "opts": self.model._meta,
                "pagamento": pagamento,
                "restante": de_centavos(restante),
                "form": form,
                "action_checkbox_name": ACTION_CHECKBOX_NAME,
            },
        )

    @staticmethod
    def _motivo_recusa(pagamento):
        if pagamento.status != Pagamento.Status.APROVADO:
            return (
                f"Pagamento #{pagamento.pk} não pode ser estornado: está "
                f"{pagamento.get_status_display().lower()}, e só pagamentos aprovados podem ser estornados."
            )
        return (
            f"Pagamento #{pagamento.pk} não pode ser estornado: a transação no provedor ainda não é "
            "conhecida (rode o comando preencher_id_transacao_externo ou aguarde a reconciliação)."
        )


@admin.register(PagamentoEvento)
class PagamentoEventoAdmin(admin.ModelAdmin):
    list_display = ["pagamento", "origem", "tipo_evento", "data_criacao"]
    list_filter = ["origem"]
    search_fields = ["pagamento__id", "tipo_evento"]
    ordering = ["-data_criacao"]
    readonly_fields = ["pagamento", "origem", "tipo_evento", "payload", "data_criacao"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
