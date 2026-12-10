"""Painel da equipe (/equipe/, #11): indicadores, suspensões, divergências
de saldo e contas recusadas, sem entrar no Django admin.

Toda view exige `is_staff` (EquipeRequeridaMixin) e a permissão da seção;
as ações pedem também a permissão própria (`suspender_*`,
`conferir_divergencia`, `sincronizar_conta`). Suspender e reativar passam
por `usuarios.suspensoes`.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView
from django.views.generic import FormView
from django.views.generic import ListView
from django.views.generic import TemplateView

from omiva.conteudos.models import Produto
from omiva.core.forms import MotivoForm
from omiva.core.forms import NotaConferenciaForm
from omiva.core.mixins import MENSAGEM_FORM_INVALIDO
from omiva.financeiro import paineis
from omiva.financeiro import services as financeiro
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import DivergenciaSaldo
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.usuarios import suspensoes
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Usuario
from omiva.usuarios.perfil import dados_perfil

POR_PAGINA = 25


class EquipeRequeridaMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Anônimo vai para o login; quem não é da equipe (`is_staff`) ou não
    tem `permission_required` recebe 403."""

    permission_required: tuple[str, ...] = ()

    def has_permission(self):
        return self.request.user.is_staff and super().has_permission()


class _BuscaMixin:
    """Busca (`q`) e filtro de suspensos (`situacao=suspensos`) das listas."""

    paginate_by = POR_PAGINA

    def get_queryset(self):
        self.busca = self.request.GET.get("q", "").strip()
        self.so_suspensos = self.request.GET.get("situacao") == "suspensos"
        return super().get_queryset()

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            busca=self.busca, so_suspensos=self.so_suspensos, **kwargs
        )


# Painel
# ------------------------------------------------------------------------------


class PainelEquipeView(EquipeRequeridaMixin, TemplateView):
    template_name = "core/equipe/painel.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        if usuario.has_perm("pagamentos.view_pagamento"):
            hoje = timezone.localdate()
            context["indicadores"] = [
                (
                    "Hoje",
                    paineis.indicadores_da_plataforma(paineis.Periodo(hoje, hoje)),
                ),
                (
                    "Este mês",
                    paineis.indicadores_da_plataforma(
                        paineis.Periodo(hoje.replace(day=1), hoje)
                    ),
                ),
            ]
            context["repasses"] = paineis.repasses_pendentes()
        pendencias = []
        if usuario.has_perm("financeiro.view_divergenciasaldo"):
            pendencias.append(
                (
                    "Divergências de saldo a conferir",
                    DivergenciaSaldo.objects.filter(conferida_em__isnull=True).count(),
                    reverse("equipe:divergencias"),
                )
            )
        if usuario.has_perm("financeiro.view_contarecebimento"):
            pendencias.append(
                (
                    "Contas recusadas no gateway",
                    ContaRecebimento.objects.filter(
                        situacao=SituacaoRecebedor.RECUSADA
                    ).count(),
                    reverse("equipe:contas_recusadas"),
                )
            )
        if usuario.has_perm("usuarios.view_usuario"):
            pendencias.append(
                (
                    "Usuários suspensos",
                    Usuario.objects.filter(is_active=False).count(),
                    reverse("equipe:usuarios") + "?situacao=suspensos",
                )
            )
        if usuario.has_perm("usuarios.view_produtor"):
            pendencias.append(
                (
                    "Produtores suspensos",
                    Produtor.objects.filter(suspenso=True).count(),
                    reverse("equipe:produtores") + "?situacao=suspensos",
                )
            )
        if usuario.has_perm("conteudos.view_produto"):
            pendencias.append(
                (
                    "Produtos suspensos",
                    Produto.objects.filter(suspenso=True).count(),
                    reverse("equipe:produtos") + "?situacao=suspensos",
                )
            )
        context["pendencias"] = pendencias
        return context


# Usuários
# ------------------------------------------------------------------------------


class UsuarioListarView(EquipeRequeridaMixin, _BuscaMixin, ListView):
    permission_required = ("usuarios.view_usuario",)
    model = Usuario
    template_name = "core/equipe/usuarios.html"
    context_object_name = "usuarios"

    def get_queryset(self):
        super().get_queryset()
        usuarios = Usuario.objects.select_related("produtor").order_by(
            "-date_joined", "-pk"
        )
        if self.busca:
            usuarios = usuarios.filter(
                Q(nome_completo__icontains=self.busca) | Q(email__icontains=self.busca)
            )
        if self.so_suspensos:
            usuarios = usuarios.filter(is_active=False)
        return usuarios


class UsuarioDetalharView(EquipeRequeridaMixin, DetailView):
    """Perfil de qualquer usuário, somente leitura, com o histórico de
    suspensões e as ações de suspender e reativar."""

    permission_required = ("usuarios.view_usuario",)
    model = Usuario
    template_name = "core/equipe/usuario.html"
    context_object_name = "usuario"

    def get_queryset(self):
        return Usuario.objects.select_related("produtor")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(dados_perfil(self.object))
        context["produtor"] = getattr(self.object, "produtor", None)
        context["suspensoes"] = self.object.suspensoes.select_related("produto", "por")[
            :50
        ]
        context["impedimento"] = suspensoes.motivo_para_nao_suspender(
            self.request.user, self.object
        )
        return context


# Produtores e produtos
# ------------------------------------------------------------------------------


class ProdutorListarView(EquipeRequeridaMixin, _BuscaMixin, ListView):
    permission_required = ("usuarios.view_produtor",)
    model = Produtor
    template_name = "core/equipe/produtores.html"
    context_object_name = "produtores"

    def get_queryset(self):
        super().get_queryset()
        produtores = (
            Produtor.objects.select_related("usuario")
            .annotate(quantos_produtos=Count("produtos"))
            .order_by("-data_criacao", "-pk")
        )
        if self.busca:
            produtores = produtores.filter(
                Q(usuario__nome_completo__icontains=self.busca)
                | Q(usuario__email__icontains=self.busca)
            )
        if self.so_suspensos:
            produtores = produtores.filter(suspenso=True)
        return produtores


class ProdutoListarView(EquipeRequeridaMixin, _BuscaMixin, ListView):
    permission_required = ("conteudos.view_produto",)
    model = Produto
    template_name = "core/equipe/produtos.html"
    context_object_name = "produtos"

    def get_queryset(self):
        super().get_queryset()
        produtos = Produto.objects.select_related("produtor__usuario").order_by(
            "-data_atualizacao", "-pk"
        )
        if self.busca:
            produtos = produtos.filter(
                Q(nome__unaccent__icontains=self.busca)
                | Q(produtor__usuario__nome_completo__icontains=self.busca)
                | Q(produtor__usuario__email__icontains=self.busca)
            )
        if self.so_suspensos:
            produtos = produtos.filter(suspenso=True)
        return produtos


class ProdutoDetalharView(EquipeRequeridaMixin, DetailView):
    permission_required = ("conteudos.view_produto",)
    model = Produto
    template_name = "core/equipe/produto.html"
    context_object_name = "produto"

    def get_queryset(self):
        return Produto.objects.select_related("produtor__usuario")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["suspensoes"] = self.object.suspensoes.select_related("por")[:50]
        context["impedimento"] = suspensoes.motivo_para_nao_suspender(
            self.request.user, self.object.produtor.usuario
        )
        return context


# Suspender e reativar
# ------------------------------------------------------------------------------


class _SuspensaoView(EquipeRequeridaMixin, FormView):
    """Formulário do motivo e a ação de suspender ou reativar um alvo.
    Cada subclasse diz o model, a ação de `usuarios.suspensoes` e para onde
    voltar."""

    form_class = MotivoForm
    template_name = "core/equipe/suspensao_form.html"
    model: type
    suspender = True
    descricao_alvo = ""

    def acao(self, alvo, motivo, *, por):
        raise NotImplementedError

    def atingido(self, alvo) -> Usuario:
        raise NotImplementedError

    def ja_esta(self, alvo) -> bool:
        """Se o alvo já está no estado que a ação levaria."""
        raise NotImplementedError

    def url_de_volta(self, alvo) -> str:
        raise NotImplementedError

    def get_queryset(self):
        return self.model.objects.all()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated or not self.has_permission():
            return self.handle_no_permission()
        self.alvo = get_object_or_404(self.get_queryset(), pk=kwargs["pk"])
        impedimento = suspensoes.motivo_para_nao_suspender(
            request.user, self.atingido(self.alvo)
        )
        if impedimento:
            messages.error(request, impedimento)
            return redirect(self.url_de_volta(self.alvo))
        if self.ja_esta(self.alvo):
            messages.info(
                request,
                "Nada a fazer: já está suspenso."
                if self.suspender
                else "Nada a fazer: não está suspenso.",
            )
            return redirect(self.url_de_volta(self.alvo))
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "obrigatorio": self.suspender}

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            alvo=self.alvo,
            descricao_alvo=self.descricao_alvo,
            suspender=self.suspender,
            url_de_volta=self.url_de_volta(self.alvo),
            **kwargs,
        )

    def form_invalid(self, form):
        messages.error(self.request, MENSAGEM_FORM_INVALIDO)
        return super().form_invalid(form)

    def form_valid(self, form):
        try:
            self.acao(self.alvo, form.cleaned_data["motivo"], por=self.request.user)
        except ValidationError as erro:
            messages.error(self.request, " ".join(erro.messages))
        else:
            verbo = "suspenso" if self.suspender else "reativado"
            messages.success(
                self.request,
                f"{self.descricao_alvo.capitalize()} {verbo}: {self.alvo}.",
            )
        return redirect(self.url_de_volta(self.alvo))


class _UsuarioSuspensaoView(_SuspensaoView):
    permission_required = ("usuarios.view_usuario", "usuarios.suspender_usuario")
    model = Usuario
    descricao_alvo = "usuário"

    def atingido(self, alvo):
        return alvo

    def ja_esta(self, alvo):
        return alvo.is_active != self.suspender

    def url_de_volta(self, alvo):
        return reverse("equipe:usuario", args=[alvo.pk])


class UsuarioSuspenderView(_UsuarioSuspensaoView):
    def acao(self, alvo, motivo, *, por):
        suspensoes.suspender_usuario(alvo, motivo, por=por)


class UsuarioReativarView(_UsuarioSuspensaoView):
    suspender = False

    def acao(self, alvo, motivo, *, por):
        suspensoes.reativar_usuario(alvo, motivo, por=por)


class _ProdutorSuspensaoView(_SuspensaoView):
    permission_required = ("usuarios.view_produtor", "usuarios.suspender_produtor")
    model = Produtor
    descricao_alvo = "produtor"

    def get_queryset(self):
        return Produtor.objects.select_related("usuario")

    def atingido(self, alvo):
        return alvo.usuario

    def ja_esta(self, alvo):
        return alvo.suspenso == self.suspender

    def url_de_volta(self, alvo):
        return reverse("equipe:produtores")


class ProdutorSuspenderView(_ProdutorSuspensaoView):
    def acao(self, alvo, motivo, *, por):
        suspensoes.suspender_produtor(alvo, motivo, por=por)


class ProdutorReativarView(_ProdutorSuspensaoView):
    suspender = False

    def acao(self, alvo, motivo, *, por):
        suspensoes.reativar_produtor(alvo, motivo, por=por)


class _ProdutoSuspensaoView(_SuspensaoView):
    permission_required = ("conteudos.view_produto", "conteudos.suspender_produto")
    model = Produto
    descricao_alvo = "produto"

    def get_queryset(self):
        return Produto.objects.select_related("produtor__usuario")

    def atingido(self, alvo):
        return alvo.produtor.usuario

    def ja_esta(self, alvo):
        return alvo.suspenso == self.suspender

    def url_de_volta(self, alvo):
        return reverse("equipe:produto", args=[alvo.pk])


class ProdutoSuspenderView(_ProdutoSuspensaoView):
    def acao(self, alvo, motivo, *, por):
        suspensoes.suspender_produto(alvo, motivo, por=por)


class ProdutoReativarView(_ProdutoSuspensaoView):
    suspender = False

    def acao(self, alvo, motivo, *, por):
        suspensoes.reativar_produto(alvo, motivo, por=por)


# Divergências e contas recusadas
# ------------------------------------------------------------------------------


class DivergenciaListarView(EquipeRequeridaMixin, ListView):
    """Abre nas pendentes; `?todas=1` mostra também as conferidas."""

    permission_required = ("financeiro.view_divergenciasaldo",)
    template_name = "core/equipe/divergencias.html"
    context_object_name = "divergencias"
    paginate_by = POR_PAGINA

    def get_queryset(self):
        self.todas = self.request.GET.get("todas") == "1"
        divergencias = DivergenciaSaldo.objects.select_related(
            "conta__usuario", "conferida_por"
        ).order_by("-data_criacao", "-pk")
        if not self.todas:
            divergencias = divergencias.filter(conferida_em__isnull=True)
        return divergencias

    def get_context_data(self, **kwargs):
        return super().get_context_data(todas=self.todas, **kwargs)


class DivergenciaConferirView(EquipeRequeridaMixin, FormView):
    permission_required = (
        "financeiro.view_divergenciasaldo",
        "financeiro.conferir_divergencia",
    )
    form_class = NotaConferenciaForm
    template_name = "core/equipe/divergencia_conferir.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated or not self.has_permission():
            return self.handle_no_permission()
        self.divergencia = get_object_or_404(
            DivergenciaSaldo.objects.select_related("conta__usuario"), pk=kwargs["pk"]
        )
        if self.divergencia.conferida_em is not None:
            messages.info(request, "Esta divergência já foi conferida.")
            return redirect("equipe:divergencias")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(divergencia=self.divergencia, **kwargs)

    def form_invalid(self, form):
        messages.error(self.request, MENSAGEM_FORM_INVALIDO)
        return super().form_invalid(form)

    def form_valid(self, form):
        try:
            financeiro.conferir_divergencia(
                self.divergencia, form.cleaned_data["nota"], por=self.request.user
            )
        except ValidationError as erro:
            messages.error(self.request, " ".join(erro.messages))
        else:
            messages.success(self.request, "Divergência marcada como conferida.")
        return redirect("equipe:divergencias")


class ContaRecusadaListarView(EquipeRequeridaMixin, ListView):
    permission_required = ("financeiro.view_contarecebimento",)
    template_name = "core/equipe/contas_recusadas.html"
    context_object_name = "contas"
    paginate_by = POR_PAGINA

    def get_queryset(self):
        return (
            ContaRecebimento.objects.filter(situacao=SituacaoRecebedor.RECUSADA)
            .select_related("usuario")
            .order_by("-data_atualizacao", "-pk")
        )


class ContaConsultarView(EquipeRequeridaMixin, View):
    """Consulta a conta no gateway de novo (POST) e grava a situação que
    vier."""

    permission_required = (
        "financeiro.view_contarecebimento",
        "financeiro.sincronizar_conta",
    )
    http_method_names = ["post"]

    def post(self, request, pk):
        conta = get_object_or_404(
            ContaRecebimento.objects.select_related("usuario"), pk=pk
        )
        try:
            mudou = financeiro.consultar_conta(conta)
        except ConsultaFalhou, ValueError:
            # ValueError: o gateway da conta não está mais registrado.
            messages.error(
                request,
                f"Não deu para consultar a conta de {conta.usuario} no gateway "
                "agora. Tente de novo mais tarde.",
            )
        else:
            situacao = conta.get_situacao_display().lower()
            if mudou:
                messages.success(
                    request, f"A conta de {conta.usuario} agora está {situacao}."
                )
            else:
                messages.info(
                    request,
                    f"O gateway confirmou: a conta de {conta.usuario} continua {situacao}.",
                )
        return redirect("equipe:contas_recusadas")
