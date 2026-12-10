import re
from datetime import date
from decimal import Decimal

from allauth.account.forms import SignupForm
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from django import forms
from django.contrib.auth import forms as admin_forms
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.core.validators import MinValueValidator
from django.forms import EmailField
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import DadosCadastrais
from .models import SocioAdministrador
from .models import Usuario
from .validadores import cnpj_valido
from .validadores import cpf_valido
from .validadores import normalizar_documento
from .validadores import normalizar_nome
from .validadores import validar_cpf
from .validadores import validar_nome_completo


class UsuarioAdminChangeForm(admin_forms.UserChangeForm):
    class Meta(admin_forms.UserChangeForm.Meta):
        model = Usuario
        field_classes = {"email": EmailField}


class UsuarioAdminCreationForm(admin_forms.AdminUserCreationForm):
    """
    Form for Usuario Creation in the Admin Area.
    To change Usuario signup, see UsuarioSignupForm and UsuarioSocialSignupForm.
    """

    class Meta(admin_forms.UserCreationForm.Meta):
        model = Usuario
        fields = ("email",)
        field_classes = {"email": EmailField}
        error_messages = {
            "email": {"unique": _("Esse e-mail já está sendo usado.")},
        }


class UsuarioSignupForm(SignupForm):
    """
    Form that will be rendered on a Usuario sign up section/screen.
    Default fields will be added automatically.
    Check UsuarioSocialSignupForm for accounts created from social.
    """


class UsuarioSocialSignupForm(SocialSignupForm):
    """
    Renders the form when Usuario has signed up using social accounts.
    Default fields will be added automatically.
    See UsuarioSignupForm otherwise.
    """


IDADE_MINIMA = 18
CAMPOS_ENDERECO = (
    "cep",
    "logradouro",
    "numero",
    "complemento",
    "bairro",
    "cidade",
    "uf",
    "ponto_referencia",
)
VALOR_MINIMO = Decimal("0.01")
WIDGET_DATA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
CAMPO_OBRIGATORIO = _("Este campo é obrigatório.")


def idade(nascimento: date, hoje: date) -> int:
    antes_do_aniversario = (hoje.month, hoje.day) < (nascimento.month, nascimento.day)
    return hoje.year - nascimento.year - antes_do_aniversario


def exigir_valor_positivo(campo: forms.DecimalField) -> None:
    campo.validators.append(MinValueValidator(VALOR_MINIMO))
    campo.widget.attrs["min"] = str(VALOR_MINIMO)


def aceitar_mascara(campo: forms.CharField, tamanho: int) -> None:
    """Deixa o campo aceitar o valor com pontuação (ex.: CEP "01310-100"); o
    clean_* do form normaliza para o tamanho do banco."""
    campo.max_length = tamanho
    campo.widget.attrs["maxlength"] = str(tamanho)
    campo.validators = [
        v for v in campo.validators if not isinstance(v, MaxLengthValidator)
    ]


def _so_digitos(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")


class DadosRecebedorFormMixin:
    """Normalização comum aos dados do recebedor e do sócio: CEP e telefone só
    com dígitos, idade mínima e atributos que o JS de endereço usa
    (`data-endereco-campo`, preenchido pelo ViaCEP)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nome in CAMPOS_ENDERECO:
            self.fields[nome].widget.attrs["data-endereco-campo"] = nome
        aceitar_mascara(self.fields["cep"], 9)
        self.fields["cep"].widget.attrs.update(
            {
                "data-mascara": "cep",
                "inputmode": "numeric",
                "autocomplete": "postal-code",
            }
        )
        aceitar_mascara(self.fields["telefone"], 15)
        self.fields["telefone"].widget.attrs.update(
            {"data-mascara": "telefone", "inputmode": "tel", "autocomplete": "tel"}
        )
        self.fields["telefone"].help_text = _("Com DDD.")

    def clean_cep(self) -> str:
        cep = _so_digitos(self.cleaned_data["cep"])
        if len(cep) != 8:  # noqa: PLR2004
            raise ValidationError(_("Informe um CEP com 8 dígitos."))
        return cep

    def clean_telefone(self) -> str:
        telefone = _so_digitos(self.cleaned_data["telefone"])
        if len(telefone) not in (10, 11):
            raise ValidationError(_("Informe o telefone com DDD (10 ou 11 dígitos)."))
        return telefone

    def validar_maioridade(self, campo: str) -> None:
        nascimento = self.cleaned_data.get(campo)
        if nascimento and idade(nascimento, timezone.localdate()) < IDADE_MINIMA:
            self.add_error(campo, _("É preciso ter pelo menos 18 anos para vender."))


class NomeCompletoField(forms.CharField):
    """O nome da conta (#30) nos formulários que o exigem: nome e sobrenome,
    com os espaços normalizados."""

    def __init__(self, **kwargs):
        kwargs.setdefault("label", _("Nome completo"))
        kwargs.setdefault("max_length", 255)
        super().__init__(validators=[validar_nome_completo], **kwargs)
        self.widget.attrs["autocomplete"] = "name"

    def to_python(self, value):
        return normalizar_nome(super().to_python(value))


class PerfilForm(forms.ModelForm):
    """Editar perfil: o nome completo da conta (#30)."""

    nome_completo = NomeCompletoField()

    class Meta:
        model = Usuario
        fields = ("nome_completo",)


class DadosCadastraisForm(DadosRecebedorFormMixin, forms.ModelForm):
    """Dados do recebedor (#3). Pessoa física ou jurídica: os campos do tipo
    escolhido são obrigatórios e os do outro tipo são apagados ao salvar.

    O nome completo é o da conta (#30), exigido nos dois tipos: o form o lê
    de `usuario` e o grava nele ao salvar."""

    CAMPOS_PF = ("cpf", "data_nascimento", "renda_mensal", "ocupacao")
    CAMPOS_PJ = (
        "cnpj",
        "razao_social",
        "nome_fantasia",
        "tipo_empresa",
        "data_fundacao",
        "faturamento_anual",
    )
    OPCIONAIS_PJ = ("tipo_empresa", "data_fundacao")
    VALIDADORES_DOCUMENTO = {"cpf": cpf_valido, "cnpj": cnpj_valido}

    nome_completo = NomeCompletoField(label=_("Seu nome completo"))
    cpf = forms.CharField(
        label=_("CPF"),
        required=False,
        max_length=14,
        widget=forms.TextInput(attrs={"data-mascara": "cpf", "inputmode": "numeric"}),
    )
    cnpj = forms.CharField(
        label=_("CNPJ"),
        required=False,
        max_length=18,
        help_text=_("Números ou o formato alfanumérico novo."),
        widget=forms.TextInput(attrs={"data-mascara": "cnpj"}),
    )

    class Meta:
        model = DadosCadastrais
        fields = (
            "tipo_pessoa",
            "data_nascimento",
            "renda_mensal",
            "ocupacao",
            "razao_social",
            "nome_fantasia",
            "tipo_empresa",
            "data_fundacao",
            "faturamento_anual",
            "telefone",
            *CAMPOS_ENDERECO,
        )
        widgets = {
            "tipo_pessoa": forms.RadioSelect,
            "data_nascimento": WIDGET_DATA,
            "data_fundacao": WIDGET_DATA,
        }
        help_texts = {
            "nome_fantasia": _("Se a empresa não tiver, repita a razão social."),
        }

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        if usuario is not None:
            self.fields["nome_completo"].initial = usuario.nome_completo
        self.fields["tipo_pessoa"].choices = DadosCadastrais.TipoPessoa.choices
        self.fields["tipo_pessoa"].initial = DadosCadastrais.TipoPessoa.FISICA
        campo_documento = "cnpj" if self.instance.pessoa_juridica else "cpf"
        self.fields[campo_documento].initial = self.instance.documento
        for nome in ("renda_mensal", "faturamento_anual"):
            exigir_valor_positivo(self.fields[nome])

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get("tipo_pessoa")
        if not tipo:
            return cleaned
        pj = tipo == DadosCadastrais.TipoPessoa.JURIDICA
        if pj:
            campos, outros, documento = self.CAMPOS_PJ, self.CAMPOS_PF, "cnpj"
        else:
            campos, outros, documento = self.CAMPOS_PF, self.CAMPOS_PJ, "cpf"
        for nome in campos:
            if nome not in self.OPCIONAIS_PJ and cleaned.get(nome) in (None, ""):
                self.add_error(nome, CAMPO_OBRIGATORIO)
        for nome in outros:
            cleaned[nome] = self.fields[nome].to_python("")

        self._validar_documento(documento)
        if pj:
            fundacao = cleaned.get("data_fundacao")
            if fundacao and fundacao > timezone.localdate():
                self.add_error("data_fundacao", _("A data não pode estar no futuro."))
        else:
            self.validar_maioridade("data_nascimento")
        return cleaned

    def _validar_documento(self, campo: str) -> None:
        valor = normalizar_documento(self.cleaned_data.get(campo, ""))
        if not valor or self.has_error(campo):
            return
        if not self.VALIDADORES_DOCUMENTO[campo](valor):
            self.add_error(campo, _("%(campo)s inválido.") % {"campo": campo.upper()})
            return
        if (
            DadosCadastrais.objects.filter(documento=valor)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            self.add_error(
                campo,
                _("Este %(campo)s já está cadastrado em outra conta.")
                % {"campo": campo.upper()},
            )
            return
        self.instance.documento = valor

    def save(self, commit=True):  # noqa: FBT002
        dados = super().save(commit=False)
        dados.usuario = self.usuario
        self.usuario.nome_completo = self.cleaned_data["nome_completo"]
        if commit:
            self.usuario.save(update_fields=["nome_completo"])
            dados.save()
        return dados


class SocioAdministradorForm(DadosRecebedorFormMixin, forms.ModelForm):
    """Sócio-administrador, obrigatório para pessoa jurídica. Fica escondido
    pelo JS quando o tipo é PF, por isso não gera o atributo `required`."""

    use_required_attribute = False

    class Meta:
        model = SocioAdministrador
        fields = (
            "nome",
            "cpf",
            "email",
            "telefone",
            "data_nascimento",
            "renda_mensal",
            "ocupacao",
            *CAMPOS_ENDERECO,
            "representante_legal",
        )
        widgets = {
            "data_nascimento": WIDGET_DATA,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aceitar_mascara(self.fields["cpf"], 14)
        self.fields["cpf"].widget.attrs.update(
            {"data-mascara": "cpf", "inputmode": "numeric"}
        )
        exigir_valor_positivo(self.fields["renda_mensal"])

    def clean_cpf(self) -> str:
        cpf = normalizar_documento(self.cleaned_data["cpf"])
        validar_cpf(cpf)
        return cpf

    def clean_representante_legal(self) -> bool:
        if not self.cleaned_data["representante_legal"]:
            raise ValidationError(
                _("Confirme que o sócio é o representante legal da empresa.")
            )
        return True

    def clean(self):
        cleaned = super().clean()
        self.validar_maioridade("data_nascimento")
        return cleaned
