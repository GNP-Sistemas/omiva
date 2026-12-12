from django import forms
from django.utils import timezone

from omiva.financeiro.paineis import MAXIMO_DIAS
from omiva.financeiro.paineis import PERIODO_PADRAO_DIAS
from omiva.financeiro.paineis import Periodo

# Atalhos de período dos painéis, em dias.
ATALHOS_DIAS = (7, 30, 90)
# Campos do GET que formam o período (`PeriodoForm`).
CAMPOS_DO_PERIODO = ("dias", "inicio", "fim")


class PeriodoForm(forms.Form):
    """Período dos painéis, por GET: um atalho (`dias`) ou as datas livres
    (`inicio` e `fim`, que têm precedência). Inválido ou vazio, vale o
    padrão de 30 dias."""

    dias = forms.TypedChoiceField(
        choices=[(dias, f"{dias} dias") for dias in ATALHOS_DIAS],
        coerce=int,
        required=False,
    )
    inicio = forms.DateField(
        label="De",
        required=False,
        widget=forms.DateInput(
            attrs={"type": "date", "class": "form-control form-control-sm"},
            format="%Y-%m-%d",
        ),
    )
    fim = forms.DateField(
        label="Até",
        required=False,
        widget=forms.DateInput(
            attrs={"type": "date", "class": "form-control form-control-sm"},
            format="%Y-%m-%d",
        ),
    )

    def clean(self):
        dados = super().clean()
        inicio, fim = dados.get("inicio"), dados.get("fim")
        if bool(inicio) != bool(fim):
            raise forms.ValidationError("Informe as duas datas do período.")
        if inicio and fim:
            if inicio > fim:
                raise forms.ValidationError("A data inicial deve ser anterior à final.")
            if (fim - inicio).days + 1 > MAXIMO_DIAS:
                raise forms.ValidationError(
                    f"Escolha um período de até {MAXIMO_DIAS} dias."
                )
        return dados

    def periodo(self) -> Periodo:
        if self.is_valid():
            dados = self.cleaned_data
            if dados["inicio"]:
                return Periodo(dados["inicio"], dados["fim"])
            if dados["dias"]:
                return Periodo.ultimos(dados["dias"])
        return Periodo.ultimos(PERIODO_PADRAO_DIAS)

    @property
    def atalho(self) -> int | None:
        """O atalho em uso, para destacá-lo (nenhum com datas livres)."""
        if self.is_valid():
            if self.cleaned_data["inicio"]:
                return None
            return self.cleaned_data["dias"] or PERIODO_PADRAO_DIAS
        return PERIODO_PADRAO_DIAS


class ContestacaoForm(forms.Form):
    """Contestação de um dia da agenda de recebíveis, enviada por e-mail à
    equipe."""

    data = forms.DateField(
        label="Data da agenda",
        widget=forms.DateInput(
            attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"
        ),
    )
    motivo = forms.CharField(
        label="O que está errado?",
        min_length=10,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 5, "class": "form-control"}),
    )

    def clean_data(self):
        data = self.cleaned_data["data"]
        if data < timezone.localdate():
            raise forms.ValidationError(
                "A agenda só tem datas futuras. Para um valor já liberado, "
                "fale com o suporte."
            )
        return data
