from django.db import models


# Create your models here.
class Modulo(models.Model):
    nome = models.CharField(max_length=100)
    descricao = models.TextField()
    foto = models.ImageField(upload_to="modulos/fotos/", blank=True, null=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class Aula(models.Model):
    modulo = models.ForeignKey(Modulo, on_delete=models.CASCADE, related_name="aulas")
    nome = models.CharField(max_length=100)
    descricao = models.TextField()
    video_url = models.UUIDField(blank=True, null=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class Material(models.Model):
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="materiais",
        null=True,
        blank=True,
    )
    nome = models.CharField(max_length=100)
    arquivo = models.FileField(upload_to="materiais/arquivos/")
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class Combo(models.Model):
    nome = models.CharField(max_length=100)
    descricao = models.TextField()
    modulos = models.ManyToManyField(
        Modulo,
        through="ComboModulo",
        related_name="combos",
    )
    materiais = models.ManyToManyField(
        Material,
        through="ComboMaterial",
        related_name="combos",
    )
    preco = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome

class ComboModulo(models.Model):
    combo = models.ForeignKey(
        Combo,
        on_delete=models.CASCADE,
        related_name="combo_modulos",
    )
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.CASCADE,
        related_name="modulo_combos",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.combo.nome} - {self.modulo.nome}"

class ComboMaterial(models.Model):
    combo = models.ForeignKey(
        Combo,
        on_delete=models.CASCADE,
        related_name="combo_materiais",
    )
    material = models.ForeignKey(
        Material,
        on_delete=models.CASCADE,
        related_name="material_combos",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.combo.nome} - {self.material.nome}"

class ModuloUsuario(models.Model):
    usuario = models.ForeignKey(
        "usuarios.Usuario",
        on_delete=models.CASCADE,
        related_name="modulos_liberados",
    )
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.CASCADE,
        related_name="usuarios_liberados",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    valido_ate = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.modulo.nome}"

class MaterialUsuario(models.Model):
    usuario = models.ForeignKey(
        "usuarios.Usuario",
        on_delete=models.CASCADE,
        related_name="materiais_liberados",
    )
    material = models.ForeignKey(
        Material,
        on_delete=models.CASCADE,
        related_name="usuarios_liberados",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    valido_ate = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.material.nome}"

class Progresso(models.Model):
    usuario = models.ForeignKey(
        "usuarios.Usuario",
        on_delete=models.CASCADE,
        related_name="progresso",
    )
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="progresso",
    )
    concluido = models.BooleanField(default=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)
    data_conclusao = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"""{self.usuario.nome} - {self.aula.nome} - {'Concluído'
                                                             if self.concluido
                                                             else 'Em andamento'}"""
