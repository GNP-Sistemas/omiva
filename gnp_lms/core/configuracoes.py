"""Registro das abas do painel de configurações do sistema.

Cada app registra suas abas (e suas tarefas agendadas) num módulo
`configuracoes.py`, carregado por `CoreConfig.ready()` como o admin faz com
`admin.py`. Uma aba precisa de `slug`, `titulo`, `ordem`, `template_name`,
`criar_form(data=None)` e `salvar(form, usuario)`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta

from django import forms
from django.contrib.admin.models import CHANGE
from django.contrib.admin.models import LogEntry
from django.contrib.admin.utils import construct_change_message
from django.db.models import Case
from django.db.models import When
from django.forms import modelform_factory
from django.forms import modelformset_factory
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask

from gnp_lms.core.models import ConfiguracaoConteudos
from gnp_lms.core.models import ConfiguracaoSistema
from gnp_lms.core.models import ConfiguracaoVendas

_abas: dict[str, object] = {}
_tarefas: dict[str, Tarefa] = {}


def registrar_aba(aba):
    _abas[aba.slug] = aba
    return aba


def abas():
    return sorted(_abas.values(), key=lambda aba: aba.ordem)


def registrar_tarefa(nome, titulo, descricao):
    """Mostra a PeriodicTask `nome` na aba Tarefas. Tarefas não registradas
    (ex.: criadas à mão no admin) ficam fora do painel."""
    _tarefas[nome] = Tarefa(nome=nome, titulo=titulo, descricao=descricao)


def _registrar_log(usuario, objeto, form):
    LogEntry.objects.log_actions(
        user_id=usuario.pk,
        queryset=[objeto],
        action_flag=CHANGE,
        change_message=construct_change_message(form, [], add=False),
        single_object=True,
    )


@dataclass(frozen=True)
class AbaConfiguracao:
    """Aba que edita um ConfiguracaoSingleton com todos os seus campos, com
    rótulos, ajudas e validators vindos do modelo. `widgets` troca o
    widget padrão de campos específicos."""

    slug: str
    titulo: str
    ordem: int
    modelo: type
    template_name: str = "core/configuracoes/_aba_formulario.html"
    widgets: dict = field(default_factory=dict)

    def criar_form(self, data=None):
        form_class = modelform_factory(
            self.modelo, fields="__all__", widgets=self.widgets
        )
        return form_class(data, instance=self.modelo.carregar(), prefix=self.slug)

    def salvar(self, form, usuario):
        if form.has_changed():
            _registrar_log(usuario, form.save(), form)


@dataclass(frozen=True)
class Tarefa:
    nome: str
    titulo: str
    descricao: str


UNIDADES = {
    IntervalSchedule.DAYS: timedelta(days=1),
    IntervalSchedule.HOURS: timedelta(hours=1),
    IntervalSchedule.MINUTES: timedelta(minutes=1),
}


def _intervalo_legivel(duracao):
    """Maior unidade que representa `duracao` sem resto (1440 min -> 1 dia)."""
    for unidade, passo in UNIDADES.items():
        if duracao >= passo and duracao % passo == timedelta(0):
            return duracao // passo, unidade
    return max(1, math.ceil(duracao / UNIDADES[IntervalSchedule.MINUTES])), (
        IntervalSchedule.MINUTES
    )


class TarefaForm(forms.ModelForm):
    """Só o intervalo e o ativa/inativa de uma PeriodicTask; task, argumentos
    e demais agendas (crontab/solar/clocked) não são expostos."""

    intervalo = forms.IntegerField(label="A cada", min_value=1)
    unidade = forms.ChoiceField(
        label="Unidade",
        choices=[
            (IntervalSchedule.MINUTES, "minutos"),
            (IntervalSchedule.HOURS, "horas"),
            (IntervalSchedule.DAYS, "dias"),
        ],
    )

    class Meta:
        model = PeriodicTask
        fields = ["enabled"]
        labels = {"enabled": "Ativa"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tarefa = _tarefas.get(self.instance.name)
        if self.instance.interval_id:
            intervalo, unidade = _intervalo_legivel(
                self.instance.interval.schedule.run_every
            )
            self.fields["intervalo"].initial = intervalo
            self.fields["unidade"].initial = unidade

    def save(self, commit=True):
        if {"intervalo", "unidade"} & set(self.changed_data):
            passo = UNIDADES[self.cleaned_data["unidade"]]
            minutos = self.cleaned_data["intervalo"] * (
                passo // UNIDADES[IntervalSchedule.MINUTES]
            )
            # Aponta para outro IntervalSchedule em vez de editar o atual,
            # que pode ser compartilhado com outras tarefas. Gravado em
            # minutos, como nas migrations que criaram a agenda.
            self.instance.interval, _ = IntervalSchedule.objects.get_or_create(
                every=minutos, period=IntervalSchedule.MINUTES
            )
        return super().save(commit)


TarefaFormSet = modelformset_factory(
    PeriodicTask, form=TarefaForm, extra=0, edit_only=True
)


@dataclass(frozen=True)
class AbaTarefas:
    """Tarefas agendadas no django-celery-beat. Salvar pela PeriodicTask
    avisa o beat (PeriodicTasks.changed), que aplica sem reiniciar."""

    slug: str = "tarefas"
    titulo: str = "Tarefas"
    ordem: int = 100
    template_name: str = "core/configuracoes/_aba_tarefas.html"

    def criar_form(self, data=None):
        queryset = PeriodicTask.objects.filter(
            name__in=list(_tarefas), interval__isnull=False
        ).order_by(
            Case(
                *(When(name=nome, then=i) for i, nome in enumerate(_tarefas)),
            )
        )
        return TarefaFormSet(data, queryset=queryset, prefix=self.slug)

    def salvar(self, formset, usuario):
        # Só os forms das tarefas existentes: forms extras enviados no POST
        # nunca viram tarefas novas.
        for form in formset.initial_forms:
            if form.has_changed():
                _registrar_log(usuario, form.save(), form)


registrar_aba(
    AbaConfiguracao(
        slug="sistema",
        titulo="Sistema",
        ordem=10,
        modelo=ConfiguracaoSistema,
        widgets={
            "cor_primaria": forms.TextInput(
                attrs={"type": "color", "class": "form-control-color"}
            ),
            "login_subtitulo": forms.Textarea(attrs={"rows": 3}),
            "rodape_descricao": forms.Textarea(attrs={"rows": 3}),
        },
    )
)
registrar_aba(
    AbaConfiguracao(slug="vendas", titulo="Vendas", ordem=20, modelo=ConfiguracaoVendas)
)
registrar_aba(
    AbaConfiguracao(
        slug="conteudos", titulo="Conteúdos", ordem=30, modelo=ConfiguracaoConteudos
    )
)
registrar_aba(AbaTarefas())
