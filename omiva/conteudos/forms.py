"""Forms da área do produtor (issue #5).

Vídeo e arquivo não chegam pelo POST do form: o navegador os envia antes, em
partes (conteudos/envios.py), e o form recebe só o id do Envio completo.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile

from omiva.conteudos import envios
from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Envio
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.models import Video
from omiva.conteudos.models import gerar_caminho_midia_protegida_arquivo
from omiva.conteudos.models import gerar_caminho_midia_protegida_video
from omiva.conteudos.ordenacao import proxima_ordem
from omiva.core.models import ConfiguracaoConteudos
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos.gateways import classe_gateway
from omiva.pagamentos.gateways import provedor_padrao

FORMATOS_CAPA = {"JPEG", "PNG", "WEBP"}


def parcelas_max_do_gateway() -> int:
    """Máximo de parcelas no cartão do gateway padrão (1 sem gateway)."""
    provedor = provedor_padrao()
    return classe_gateway(provedor).capacidades.parcelas_max if provedor else 1


class ProdutoForm(forms.ModelForm):
    """Cadastro e edição do produto pelo dono. O tipo só aparece na criação
    (não muda depois); "em alta" e a suspensão são só da staff."""

    class Meta:
        model = Produto
        fields = [
            "tipo",
            "nome",
            "descricao",
            "foto",
            "preco",
            "parcelas_sem_juros",
            "garantia_dias",
        ]
        labels = {"foto": "Imagem de capa", "preco": "Preço (R$)"}
        help_texts = {
            "tipo": "Curso tem módulos e aulas; e-book tem arquivos. Não muda depois.",
            "descricao": "Texto simples; as quebras de linha são mantidas.",
        }
        widgets = {
            "descricao": forms.Textarea(attrs={"rows": 6}),
            "foto": forms.ClearableFileInput(
                attrs={"accept": "image/jpeg,image/png,image/webp"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["tipo"]
        self.preco_minimo = ConfiguracaoVendas.carregar().preco_minimo_produto
        valor = f"{self.preco_minimo:.2f}".replace(".", ",")
        self.fields["preco"].help_text = f"Mínimo de R$ {valor}."
        self._campo_parcelas_sem_juros()

    def _campo_parcelas_sem_juros(self):
        """Opções de 1 (nenhuma) até o máximo de parcelas do gateway padrão.
        Um valor já salvo acima do máximo continua na lista: o checkout só
        oferece até o máximo do gateway."""
        maximo = parcelas_max_do_gateway()
        atual = self.instance.parcelas_sem_juros or 1
        escolhas = [(1, "Nenhuma: o comprador paga os juros do parcelamento")]
        escolhas += [
            (n, f"Até {n}x sem juros") for n in range(2, max(maximo, atual) + 1)
        ]
        self.fields["parcelas_sem_juros"] = forms.TypedChoiceField(
            label="Parcelas sem juros no cartão",
            choices=escolhas,
            coerce=int,
            initial=atual,
            help_text=(
                "Nas parcelas sem juros, o comprador paga o preço dividido e os "
                "juros do parcelamento saem da sua parte. Acima delas, o "
                "comprador paga os juros."
            ),
        )

    def clean_preco(self):
        preco = self.cleaned_data["preco"]
        if preco is not None and preco < self.preco_minimo:
            valor = f"{self.preco_minimo:.2f}".replace(".", ",")
            msg = f"O preço mínimo é R$ {valor}."
            raise ValidationError(msg)
        return preco

    def clean_foto(self):
        foto = self.cleaned_data.get("foto")
        if not isinstance(foto, UploadedFile):
            return foto
        limite_mb = ConfiguracaoConteudos.carregar().capa_tamanho_maximo_mb
        if foto.size > limite_mb * envios.MB:
            msg = f"A imagem passa do limite de {limite_mb} MB."
            raise ValidationError(msg)
        imagem = getattr(foto, "image", None)
        if imagem is None or imagem.format not in FORMATOS_CAPA:
            msg = "Envie a capa em JPG, PNG ou WebP."
            raise ValidationError(msg)
        return foto


class ModuloForm(forms.ModelForm):
    class Meta:
        model = Modulo
        fields = ["nome", "descricao"]
        widgets = {"descricao": forms.Textarea(attrs={"rows": 3})}


class _EnvioMixin:
    """Campo escondido com o id do Envio, preenchido pelo
    envio_em_partes.js quando o upload termina."""

    finalidade_envio: str

    def _envio(self, nome_campo):
        envio_id = self.cleaned_data.get(nome_campo)
        if not envio_id:
            return None
        return envios.envio_completo(self.usuario, envio_id, self.finalidade_envio)


class AulaForm(_EnvioMixin, forms.ModelForm):
    """Aula de um curso, com o vídeo opcional. A aula pode ir para outro
    módulo do mesmo curso; o vídeo novo substitui o anterior e gera o HLS
    de novo (conteudos/signals.py)."""

    finalidade_envio = Envio.Finalidade.VIDEO

    video_envio = forms.UUIDField(required=False, widget=forms.HiddenInput)
    remover_video = forms.BooleanField(required=False, label="Remover o vídeo")

    class Meta:
        model = Aula
        fields = ["modulo", "nome", "descricao"]
        widgets = {"descricao": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, produto, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.fields["modulo"].queryset = produto.modulos.all()
        self.fields["modulo"].empty_label = None
        if not self._video_atual():
            del self.fields["remover_video"]

    def _video_atual(self):
        if not self.instance.pk:
            return None
        return Video.objects.filter(aula=self.instance).first()

    def clean_video_envio(self):
        return self._envio("video_envio")

    def save(self, commit=True):
        aula = super().save(commit=False)
        if "modulo" in self.changed_data or not aula.pk:
            aula.ordem = proxima_ordem(Aula.objects.filter(modulo=aula.modulo))
        aula.save()
        self._aplicar_video(aula)
        return aula

    def _aplicar_video(self, aula):
        envio = self.cleaned_data.get("video_envio")
        video = self._video_atual()
        if envio is not None:
            destino = gerar_caminho_midia_protegida_video(None, envio.nome_original)
            nome = envio.nome_original[:100]
            envios.consumir_envio(envio, destino)
            if video is None:
                Video.objects.create(aula=aula, nome=nome, video_url=destino)
            else:
                video.nome = nome
                video.video_url = destino
                video.save()
        elif video is not None and self.cleaned_data.get("remover_video"):
            video.delete()


class ArquivoForm(_EnvioMixin, forms.ModelForm):
    """Arquivo de um produto: conteúdo do e-book ou material do curso, este
    opcionalmente ligado a uma aula. Na edição, o envio é opcional e troca
    o arquivo (o antigo sai do disco, conteudos/signals.py)."""

    finalidade_envio = Envio.Finalidade.ARQUIVO

    arquivo_envio = forms.UUIDField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Arquivo
        fields = ["nome", "aula"]
        help_texts = {
            "nome": "É o nome que o comprador vê e recebe no download.",
            "aula": "Deixe em branco para material do curso inteiro.",
        }

    def __init__(self, *args, produto, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.produto = produto
        self.instance.produto = produto
        if produto.eh_curso:
            self.fields["aula"].queryset = Aula.objects.filter(
                modulo__produto=produto
            ).select_related("modulo")
            self.fields["aula"].empty_label = "Material do curso (sem aula)"
        else:
            del self.fields["aula"]

    def clean_arquivo_envio(self):
        envio = self._envio("arquivo_envio")
        if envio is None and not self.instance.pk:
            msg = "Selecione o arquivo e aguarde o envio terminar."
            raise ValidationError(msg)
        return envio

    def save(self, commit=True):
        arquivo = super().save(commit=False)
        envio = self.cleaned_data.get("arquivo_envio")
        if envio is not None:
            destino = gerar_caminho_midia_protegida_arquivo(None, envio.nome_original)
            envios.consumir_envio(envio, destino)
            arquivo.arquivo_url = destino
        arquivo.save()
        return arquivo
