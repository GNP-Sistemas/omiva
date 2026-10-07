from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.files.storage import storages
from django.utils.functional import cached_property


class MidiaProtegidaStorage(FileSystemStorage):
    """Storage dos vídeos e arquivos pagos, fora do volume servido em /media/.

    A raiz vem de settings.MIDIA_PROTEGIDA_ROOT, lida na hora (e não fixada
    em OPTIONS["location"]), para que override_settings nos testes também
    valha para os FileFields — que guardam a instância do storage desde o
    carregamento dos models.

    Mídia protegida não tem URL pública: o acesso passa sempre pelas views de
    gnp_lms/conteudos/midia_protegida.py, que checam a posse a cada
    requisição. Por isso url() devolve vazio em vez de um caminho servível.
    """

    @cached_property
    def base_location(self):
        return self._value_or_setting(self._location, settings.MIDIA_PROTEGIDA_ROOT)

    def _clear_cached_properties(self, setting, **kwargs):
        super()._clear_cached_properties(setting, **kwargs)
        if setting == "MIDIA_PROTEGIDA_ROOT":
            self.__dict__.pop("base_location", None)
            self.__dict__.pop("location", None)

    def url(self, name):
        return ""


def storage_midia_protegida():
    return storages["midia_protegida"]
