from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import CharField
from django.db.models import EmailField
from django.utils.translation import gettext_lazy as _

from .managers import UserManager


class Usuario(AbstractUser):
    """
    Default custom user model for Omiva.
    If adding fields that need to be filled at user signup,
    check forms.SignupForm and forms.SocialSignupForms accordingly.
    """

    # First and last name do not cover name patterns around the globe
    nome = CharField(_("Nome do usuário"), blank=True, max_length=255)
    first_name = None  # type: ignore[assignment]
    last_name = None  # type: ignore[assignment]
    email = EmailField(_("Endereço de e-mail"), unique=True)
    username = None  # type: ignore[assignment]
    cpf = CharField(
        _("CPF"),
        max_length=11,
        blank=True,
        help_text=_("Só dígitos. Preenchido na primeira compra."),
    )
    telefone = CharField(
        _("Celular"),
        max_length=11,
        blank=True,
        help_text=_("Com DDD, só dígitos. Preenchido na primeira compra."),
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects: ClassVar[UserManager] = UserManager()

    @property
    def iniciais(self) -> str:
        """Iniciais do primeiro e do último nome, para o avatar do perfil.
        Sem nome, usa a primeira letra do e-mail."""
        partes = self.nome.split()
        if not partes:
            return self.email[:1].upper()
        if len(partes) == 1:
            return partes[0][:1].upper()
        return (partes[0][:1] + partes[-1][:1]).upper()

    @property
    def eh_produtor(self) -> bool:
        return Produtor.objects.filter(usuario=self).exists()


class UF(models.TextChoices):
    AC = "AC", "Acre"
    AL = "AL", "Alagoas"
    AP = "AP", "Amapá"
    AM = "AM", "Amazonas"
    BA = "BA", "Bahia"
    CE = "CE", "Ceará"
    DF = "DF", "Distrito Federal"
    ES = "ES", "Espírito Santo"
    GO = "GO", "Goiás"
    MA = "MA", "Maranhão"
    MT = "MT", "Mato Grosso"
    MS = "MS", "Mato Grosso do Sul"
    MG = "MG", "Minas Gerais"
    PA = "PA", "Pará"
    PB = "PB", "Paraíba"
    PR = "PR", "Paraná"
    PE = "PE", "Pernambuco"
    PI = "PI", "Piauí"
    RJ = "RJ", "Rio de Janeiro"
    RN = "RN", "Rio Grande do Norte"
    RS = "RS", "Rio Grande do Sul"
    RO = "RO", "Rondônia"
    RR = "RR", "Roraima"
    SC = "SC", "Santa Catarina"
    SP = "SP", "São Paulo"
    SE = "SE", "Sergipe"
    TO = "TO", "Tocantins"


class Endereco(models.Model):
    """Campos de endereço do recebedor no gateway (CEP com 8 dígitos, UF em
    sigla)."""

    cep = models.CharField(_("CEP"), max_length=8)
    logradouro = models.CharField(_("Logradouro"), max_length=255)
    numero = models.CharField(_("Número"), max_length=20)
    complemento = models.CharField(_("Complemento"), max_length=255, blank=True)
    bairro = models.CharField(_("Bairro"), max_length=255)
    cidade = models.CharField(_("Cidade"), max_length=255)
    uf = models.CharField(_("UF"), max_length=2, choices=UF)
    ponto_referencia = models.CharField(
        _("Ponto de referência"), max_length=255, blank=True
    )

    class Meta:
        abstract = True


class DadosCadastrais(Endereco):
    """Dados que o gateway exige para cadastrar o usuário como recebedor.

    Um registro por usuário, compartilhado pelos papéis que recebem dinheiro
    (produtor agora, afiliado na #10). Pessoa física preenche os campos de PF;
    pessoa jurídica, os de PJ e o `SocioAdministrador`. O documento (CPF ou
    CNPJ, sem pontuação) é único: uma pessoa, uma conta recebedora.
    """

    class TipoPessoa(models.TextChoices):
        FISICA = "PF", _("Pessoa física")
        JURIDICA = "PJ", _("Pessoa jurídica")

    class TipoEmpresa(models.TextChoices):
        MEI = "MEI", "MEI"
        EI = "EI", _("Empresário individual (EI)")
        SLU = "SLU", _("Sociedade limitada unipessoal (SLU)")
        LTDA = "LTDA", _("Sociedade limitada (LTDA)")
        SA = "SA", _("Sociedade anônima (S.A.)")
        OUTRO = "OUTRO", _("Outro")

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name="dados_cadastrais"
    )
    tipo_pessoa = models.CharField(
        _("Tipo de pessoa"), max_length=2, choices=TipoPessoa.choices
    )
    documento = models.CharField(_("CPF ou CNPJ"), max_length=14, unique=True)
    telefone = models.CharField(_("Telefone"), max_length=11)

    # Pessoa física
    nome_completo = models.CharField(_("Nome completo"), max_length=255, blank=True)
    data_nascimento = models.DateField(_("Data de nascimento"), null=True, blank=True)
    renda_mensal = models.DecimalField(
        _("Renda mensal"), max_digits=12, decimal_places=2, null=True, blank=True
    )
    ocupacao = models.CharField(_("Ocupação"), max_length=255, blank=True)

    # Pessoa jurídica
    razao_social = models.CharField(_("Razão social"), max_length=255, blank=True)
    nome_fantasia = models.CharField(_("Nome fantasia"), max_length=255, blank=True)
    faturamento_anual = models.DecimalField(
        _("Faturamento anual"), max_digits=14, decimal_places=2, null=True, blank=True
    )
    tipo_empresa = models.CharField(
        _("Tipo de empresa"), max_length=5, choices=TipoEmpresa.choices, blank=True
    )
    data_fundacao = models.DateField(_("Data de fundação"), null=True, blank=True)

    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("dados cadastrais")
        verbose_name_plural = _("dados cadastrais")

    def __str__(self) -> str:
        return self.nome_completo or self.razao_social or str(self.usuario)

    @property
    def pessoa_juridica(self) -> bool:
        return self.tipo_pessoa == self.TipoPessoa.JURIDICA


class SocioAdministrador(Endereco):
    """Sócio-administrador da pessoa jurídica, que o gateway pede junto com o
    CNPJ (o representante legal da empresa)."""

    dados_cadastrais = models.OneToOneField(
        DadosCadastrais, on_delete=models.CASCADE, related_name="socio_administrador"
    )
    nome = models.CharField(_("Nome completo"), max_length=255)
    cpf = models.CharField(_("CPF"), max_length=11)
    email = models.EmailField(_("E-mail"))
    telefone = models.CharField(_("Telefone"), max_length=11)
    data_nascimento = models.DateField(_("Data de nascimento"))
    renda_mensal = models.DecimalField(
        _("Renda mensal"), max_digits=12, decimal_places=2
    )
    ocupacao = models.CharField(_("Ocupação"), max_length=255)
    representante_legal = models.BooleanField(
        _("Declaro que é o representante legal da empresa"), default=False
    )

    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("sócio-administrador")
        verbose_name_plural = _("sócios-administradores")

    def __str__(self) -> str:
        return self.nome


class Produtor(models.Model):
    """Papel de produtor: o usuário que vende. Ativado pelo próprio usuário em
    "Quero vender", sem aprovação, junto com os `DadosCadastrais`. A
    suspensão fica para o painel da staff (#11)."""

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name="produtor"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("produtor")
        verbose_name_plural = _("produtores")

    def __str__(self) -> str:
        return str(self.usuario)
