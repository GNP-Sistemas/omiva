from django import forms

from omiva.vendas.models import Cupom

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
    """Cupom do produtor logado: só os produtos dele aparecem na lista, e o
    código é único entre os cupons dele (em maiúsculas)."""

    class Meta:
        model = Cupom
        fields = [
            "codigo",
            "tipo",
            "valor",
            "produtos",
            "data_inicio",
            "data_fim",
            "uso_maximo",
            "ativo",
        ]
        widgets = {**_DATA_WIDGETS, "produtos": forms.CheckboxSelectMultiple}

    def __init__(self, *args, produtor, **kwargs):
        super().__init__(*args, **kwargs)
        self.produtor = produtor
        self.instance.produtor = produtor
        self.fields["produtos"].queryset = produtor.produtos.order_by("nome", "pk")

    def clean_codigo(self):
        codigo = self.cleaned_data["codigo"].strip().upper()
        repetido = (
            Cupom.objects.filter(produtor=self.produtor, codigo=codigo)
            .exclude(pk=self.instance.pk)
            .exists()
        )
        if repetido:
            msg = "Você já tem um cupom com este código."
            raise forms.ValidationError(msg)
        return codigo

    def clean(self):
        cleaned_data = super().clean()
        _validar_periodo_e_valor(cleaned_data, self.add_error)
        return cleaned_data
