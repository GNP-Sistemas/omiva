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
        elif not ArquivoUsuario.objects.filter(usuario=self.request.user, arquivo=self.get_object()) or not request.user.is_superuser:
            raise PermissionDenied("Arquivo não liberado para o usuário.")
        return super().dispatch(request, *args, **kwargs)

class ModuloUsuarioLiberadoMixin:
    """Verifica se o módulo está liberado para o usuário."""
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        elif not ModuloUsuario.objects.filter(usuario=self.request.user, modulo=self.get_object().modulo) or not request.user.is_superuser:
            raise PermissionDenied("Módulo não liberado para o usuário.")
        return super().dispatch(request, *args, **kwargs)

class AulaUsuarioLiberadoMixin:
    """Verifica se a aula está liberada para o usuário."""
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise Http404
        elif not AulaUsuario.objects.filter(usuario=self.request.user, aula=self.get_object()) or not request.user.is_superuser:
            raise PermissionDenied("Aula não liberada para o usuário.")
        return super().dispatch(request, *args, **kwargs)