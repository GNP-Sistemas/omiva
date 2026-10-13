"""O collectstatic de produção roda na subida do container (/start) e derruba o
Django se falhar. O storage com manifest reescreve as referências entre
estáticos (url() do CSS, import e sourceMappingURL do JS) e exige que o
arquivo referenciado exista: um vendor copiado sem o .map já quebrou o deploy
da v1.0.0."""

from __future__ import annotations

from django.core.management import call_command
from django.test import override_settings


def test_collectstatic_com_storage_de_producao(tmp_path):
    storages = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    static_root = tmp_path / "static"
    with override_settings(STATIC_ROOT=str(static_root), STORAGES=storages):
        call_command("collectstatic", interactive=False, verbosity=0)

    assert (static_root / "staticfiles.json").exists()
