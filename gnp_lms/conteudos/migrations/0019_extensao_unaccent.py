from django.contrib.postgres.operations import UnaccentExtension
from django.db import migrations


class Migration(migrations.Migration):
    """Extensão unaccent do PostgreSQL, usada pela busca do catálogo para
    ignorar acentos (issue #246)."""

    dependencies = [
        ("conteudos", "0018_progresso_por_tempo_de_video"),
    ]

    operations = [
        UnaccentExtension(),
    ]
