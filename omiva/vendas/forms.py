import re

from django import forms

from omiva.usuarios.forms import NomeCompletoField
from omiva.usuarios.validadores import cpf_valido
from omiva.usuarios.validadores import nome_completo_valido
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


class CheckoutForm(forms.Form):
    """Dados do comprador no checkout por produto (#7). Para quem está
    logado, o e-mail é o da conta (não muda aqui) e nome, CPF e celular vêm
    preenchidos da conta. O nome é o da conta (#30): o de quem já é
    recebedor, se válido, também não muda aqui (o gateway tem o cadastro com
    ele), só pelo perfil. Meio, parcelas e token do cartão também chegam no
    POST e são lidos pelo pagamento (pagamentos.views.IniciarPagamentoMixin).
    """

    nome = NomeCompletoField()
    email = forms.EmailField(label="E-mail")
    cpf = forms.CharField(
        label="CPF",
        max_length=14,
        widget=forms.TextInput(
            attrs={"data-mascara": "cpf", "inputmode": "numeric"},
        ),
    )
    telefone = forms.CharField(
        label="Celular",
        max_length=15,
        help_text="Com DDD.",
        widget=forms.TextInput(
            attrs={
                "data-mascara": "telefone",
                "inputmode": "tel",
                "autocomplete": "tel",
            }
        ),
    )
    cupom = forms.CharField(label="Cupom de desconto", max_length=50, required=False)
    chave = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].widget.attrs["autocomplete"] = "email"
        if usuario is not None and usuario.is_authenticated:
            self.fields["email"].disabled = True
            self.fields["email"].help_text = "O e-mail da sua conta."
            self.initial.setdefault("email", usuario.email)
            self.initial.setdefault("nome", usuario.nome_completo)
            if usuario.eh_recebedor and nome_completo_valido(usuario.nome_completo):
                self.initial["nome"] = usuario.nome_completo
                self.fields["nome"].disabled = True
                self.fields["nome"].help_text = "Para trocar, edite seu perfil."
            self.initial.setdefault("cpf", usuario.cpf)
            self.initial.setdefault("telefone", usuario.telefone)

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean_cpf(self):
        cpf = re.sub(r"\D", "", self.cleaned_data["cpf"])
        if not cpf_valido(cpf):
            msg = "CPF inválido."
            raise forms.ValidationError(msg)
        return cpf

    def clean_telefone(self):
        telefone = re.sub(r"\D", "", self.cleaned_data["telefone"])
        if len(telefone) not in (10, 11):
            msg = "Informe o celular com DDD."
            raise forms.ValidationError(msg)
        return telefone

    def clean_cupom(self):
        return self.cleaned_data["cupom"].strip().upper()
