from django import forms
from django.forms import modelformset_factory

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote
from gnp_lms.usuarios.models import Usuario
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import PedidoItem
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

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


def _produtos_field(queryset, label):
    return forms.ModelMultipleChoiceField(
        queryset=queryset,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label=label,
    )


class PromocaoForm(forms.ModelForm):
    """Dados da promoção + produtos aos quais ela se aplica.

    Os produtos viram PromocaoItem (um por produto); a view chama
    salvar_itens() depois de salvar a promoção.
    """

    _CAMPO_ITEM = {"modulos": "modulo", "arquivos": "arquivo", "pacotes": "pacote"}

    modulos = _produtos_field(Modulo.objects.order_by("nome"), "Módulos")
    arquivos = _produtos_field(Arquivo.objects.order_by("nome"), "Arquivos")
    pacotes = _produtos_field(Pacote.objects.order_by("nome"), "Pacotes")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            itens = self.instance.promocao_itens.all()
            for campo, campo_item in self._CAMPO_ITEM.items():
                self.initial[campo] = [
                    getattr(item, f"{campo_item}_id")
                    for item in itens
                    if getattr(item, f"{campo_item}_id")
                ]

    def salvar_itens(self):
        """Sincroniza os PromocaoItem da promoção com os produtos marcados."""
        promocao = self.instance
        for campo, campo_item in self._CAMPO_ITEM.items():
            selecionados = set(self.cleaned_data[campo])
            existentes = {
                getattr(item, campo_item): item
                for item in promocao.promocao_itens.filter(
                    **{f"{campo_item}__isnull": False}
                ).select_related(campo_item)
            }
            for produto, item in existentes.items():
                if produto not in selecionados:
                    item.delete()
            PromocaoItem.objects.bulk_create(
                PromocaoItem(promocao=promocao, **{campo_item: produto})
                for produto in selecionados - existentes.keys()
            )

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
