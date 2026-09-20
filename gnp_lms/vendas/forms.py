from django import forms
from django.forms import modelformset_factory

from gnp_lms.usuarios.models import Usuario
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import PedidoItem
from gnp_lms.vendas.models import Promocao

_DATA_WIDGETS = {
    "data_inicio": forms.DateTimeInput(attrs={"type": "datetime-local"}),
    "data_fim": forms.DateTimeInput(attrs={"type": "datetime-local"}),
}


def _validar_periodo_e_valor(cleaned_data, add_error):
    data_inicio = cleaned_data.get("data_inicio")
    data_fim = cleaned_data.get("data_fim")
    if data_inicio and data_fim and data_fim <= data_inicio:
        add_error("data_fim", "A data de fim deve ser posterior à data de início.")

    tipo = cleaned_data.get("tipo")
    valor = cleaned_data.get("valor")
    if valor is not None and valor <= 0:
        add_error("valor", "O valor deve ser maior que zero.")
    elif tipo == "percentual" and valor is not None and valor > 100:
        add_error("valor", "Um desconto percentual não pode ser maior que 100.")


class CupomForm(forms.ModelForm):
    class Meta:
        model = Cupom
        fields = [
            "codigo",
            "tipo",
            "valor",
            "data_inicio",
            "data_fim",
            "uso_maximo",
            "ativo",
        ]
        widgets = _DATA_WIDGETS

    def clean(self):
        cleaned_data = super().clean()
        _validar_periodo_e_valor(cleaned_data, self.add_error)
        return cleaned_data


class PromocaoForm(forms.ModelForm):
    class Meta:
        model = Promocao
        fields = [
            "nome",
            "descricao",
            "tipo",
            "valor",
            "data_inicio",
            "data_fim",
            "ativo",
        ]
        widgets = _DATA_WIDGETS

    def clean(self):
        cleaned_data = super().clean()
        _validar_periodo_e_valor(cleaned_data, self.add_error)
        return cleaned_data


class CarrinhoCupomForm(forms.Form):
    """Formulário simples para aplicar um cupom ao carrinho (não é ModelForm:
    a validação de negócio — ativo, período, uso máximo — é feita na view,
    que já tem acesso ao carrinho para calcular o valor do desconto).
    """

    codigo = forms.CharField(max_length=50)


class PedidoAdminForm(forms.Form):
    """Dados do pedido em si (fora dos itens) para PedidoAdminCriarView."""

    usuario = forms.ModelChoiceField(queryset=Usuario.objects.all(), label="Usuário")
    pular_pagamento = forms.BooleanField(
        required=False,
        label="Pular pagamento (marcar como pago sem cobrar no gateway)",
    )


class PedidoItemAdminForm(forms.ModelForm):
    class Meta:
        model = PedidoItem
        fields = ["modulo", "arquivo", "pacote"]


# Usado por PedidoAdminCriarView para montar as linhas de item do pedido.
# queryset=PedidoItem.objects.none() é passado na view: este formset só cria
# itens novos, nunca edita/lista os existentes.
PedidoItemFormSet = modelformset_factory(
    PedidoItem,
    form=PedidoItemAdminForm,
    extra=3,
)
