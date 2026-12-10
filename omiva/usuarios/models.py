from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.db.models import CharField
from django.db.models import EmailField
from django.utils.translation import gettext_lazy as _

from .managers import UserManager
from .validadores import normalizar_nome
from .validadores import validar_nome_completo


class Usuario(AbstractUser):
    """
    Default custom user model for Omiva.
    If adding fields that need to be filled at user signup,
    check forms.SignupForm and forms.SocialSignupForms accordingly.
    """

    # O nome da pessoa, um só (#30): exigido ao vender, receber e comprar,
    # mas opcional no cadastro do site.
    nome_completo = CharField(
        _("Nome completo"),
        blank=True,
        max_length=255,
        validators=[validar_nome_completo],
    )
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

    class Meta(AbstractUser.Meta):
        permissions = [
            # Suspender e reativar pelo painel da equipe (usuarios.suspensoes).
            ("suspender_usuario", "Pode suspender e reativar usuário"),
        ]

    @property
    def iniciais(self) -> str:
        """Iniciais do primeiro e do último nome, para o avatar do perfil.
        Sem nome, usa a primeira letra do e-mail."""
        partes = self.nome_completo.split()
        if not partes:
            return self.email[:1].upper()
        if len(partes) == 1:
            return partes[0][:1].upper()
        return (partes[0][:1] + partes[-1][:1]).upper()

    @property
    def eh_produtor(self) -> bool:
        return Produtor.objects.filter(usuario=self).exists()

    @property
    def eh_recebedor(self) -> bool:
        """Produtor ou quem tem os dados cadastrais (o afiliado, #10): já
        tem, ou vai ter, o cadastro de recebedor no gateway com este nome."""
        return (
            DadosCadastrais.objects.filter(usuario=self).exists()
            or Produtor.objects.filter(usuario=self).exists()
        )

    def save(self, *args, **kwargs):
        self.nome_completo = normalizar_nome(self.nome_completo)
        super().save(*args, **kwargs)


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

    # Pessoa física (o nome fica na conta: Usuario.nome_completo, #30)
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
        return self.razao_social or self.usuario.nome_completo or str(self.usuario)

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
    "Quero vender", sem aprovação, junto com os `DadosCadastrais`.

    Suspenso pela equipe (#11), ele entra, compra, vê a área do produtor e
    saca o saldo, mas os produtos dele saem da venda e ele não publica.
    Suspender e reativar só por `usuarios.suspensoes`, que registra e avisa.
    """

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name="produtor"
    )
    suspenso = models.BooleanField(default=False, editable=False)
    motivo_suspensao = models.TextField(
        blank=True, editable=False, verbose_name="Motivo da suspensão"
    )
    suspenso_em = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name="Suspenso em"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("produtor")
        verbose_name_plural = _("produtores")
        permissions = [
            ("suspender_produtor", "Pode suspender e reativar produtor"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(suspenso=False, suspenso_em__isnull=True)
                | Q(suspenso=True, suspenso_em__isnull=False),
                name="usuarios_produtor_suspenso_com_data",
            ),
        ]

    def __str__(self) -> str:
        return str(self.usuario)

    @property
    def nome_publico(self) -> str:
        """O nome do "Por" na página do produto e no checkout (#30): o nome
        fantasia (ou a razão social) na pessoa jurídica e o nome completo na
        física. Vazio se o produtor não tiver nome nenhum."""
        dados = DadosCadastrais.objects.filter(usuario_id=self.usuario_id).first()
        if dados is not None and dados.pessoa_juridica:
            return dados.nome_fantasia or dados.razao_social
        return self.usuario.nome_completo

    def suspender(self, motivo):
        """Só o estado; quem suspende é `usuarios.suspensoes`."""
        motivo = motivo.strip()
        if not motivo:
            msg = "Informe o motivo da suspensão."
            raise ValidationError(msg)
        self.suspenso = True
        self.motivo_suspensao = motivo
        self.suspenso_em = timezone.now()
        self.save(
            update_fields=[
                "suspenso",
                "motivo_suspensao",
                "suspenso_em",
                "data_atualizacao",
            ]
        )

    def reativar(self):
        self.suspenso = False
        self.motivo_suspensao = ""
        self.suspenso_em = None
        self.save(
            update_fields=[
                "suspenso",
                "motivo_suspensao",
                "suspenso_em",
                "data_atualizacao",
            ]
        )


class Suspensao(models.Model):
    """Registro de auditoria de cada suspensão e reativação feita pela
    equipe (#11). Nunca é editado nem apagado; o estado atual fica no
    próprio alvo (`Usuario.is_active`, `Produtor.suspenso`,
    `Produto.suspenso`).

    Attributes:
        alvo (str): O que foi suspenso: usuário, produtor ou produto.
        acao (str): Suspensão ou reativação.
        usuario (Usuario): O usuário atingido (no produto, o dono dele).
        produto (Produto): O produto, quando o alvo é um produto.
        motivo (str): Obrigatório na suspensão, opcional na reativação.
        por (Usuario): Quem da equipe fez.
    """

    class Alvo(models.TextChoices):
        USUARIO = "usuario", "Usuário"
        PRODUTOR = "produtor", "Produtor"
        PRODUTO = "produto", "Produto"

    class Acao(models.TextChoices):
        SUSPENSAO = "suspensao", "Suspensão"
        REATIVACAO = "reativacao", "Reativação"

    alvo = models.CharField(max_length=10, choices=Alvo.choices)
    acao = models.CharField(max_length=10, choices=Acao.choices)
    usuario = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name="suspensoes"
    )
    produto = models.ForeignKey(
        "conteudos.Produto",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="suspensoes",
    )
    motivo = models.TextField(blank=True)
    por = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        related_name="suspensoes_feitas",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("suspensão")
        verbose_name_plural = _("suspensões")
        ordering = ["-data_criacao", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(alvo="produto", produto__isnull=False)
                | (~Q(alvo="produto") & Q(produto__isnull=True)),
                name="usuarios_suspensao_produto_so_no_alvo_produto",
            ),
            models.CheckConstraint(
                condition=~Q(acao="suspensao", motivo=""),
                name="usuarios_suspensao_com_motivo",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_acao_display()} de {self.get_alvo_display().lower()}: {self.usuario}"
