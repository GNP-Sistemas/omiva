from gnp_lms.conteudos.models import ArquivoUsuario
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario
from django.core.exceptions import PermissionDenied
from django.http import Http404


class ArquivoUsuarioLiberadoMixin:
    """Verifica se o arquivo está liberado para o usuário."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        elif (
            not request.user.is_superuser
            and not ArquivoUsuario.objects.filter(
                usuario=self.request.user, arquivo=self.get_object()
            ).exists()
        ):
            raise PermissionDenied("Arquivo não liberado para o usuário.")
        return super().dispatch(request, *args, **kwargs)


class ModuloUsuarioLiberadoMixin:
    """Verifica se o módulo está liberado para o usuário."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        elif (
            not request.user.is_superuser
            and not ModuloUsuario.objects.filter(
                usuario=self.request.user, modulo=self.get_object().modulo
            ).exists()
        ):
            raise PermissionDenied("Módulo não liberado para o usuário.")
        return super().dispatch(request, *args, **kwargs)


class AulaUsuarioLiberadoMixin:
    """Filtra as aulas liberadas para o usuário (List e Detail)."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()

        if self.request.user.is_superuser:
            return queryset

        aulas_liberadas_ids = AulaUsuario.objects.filter(
            usuario=self.request.user
        ).values_list("aula_id", flat=True)

        return queryset.filter(id__in=aulas_liberadas_ids)
