"""Regras de dinheiro: rateio de cada venda, livro-razão, contas de
recebimento, repasse e a conferência diária com o gateway.

Os lançamentos nascem como efeito de `pagamentos.services.aplicar_status`
(venda aprovada, estorno, contestação perdida): nenhum outro caminho mexe
no saldo de uma venda. Todos os efeitos são idempotentes (`Lancamento.chave`),
porque webhooks são reentregues e a reconciliação repete consultas.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import mail_admins
from django.db import transaction
from django.db.models import Q
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from omiva.core.emails import agendar_email
from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import DivergenciaSaldo
from omiva.financeiro.models import Lancamento
from omiva.financeiro.models import Rateio
from omiva.financeiro.models import Repasse
from omiva.financeiro.rateio import Calculo
from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import calcular
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import dividir
from omiva.financeiro.rateio import para_centavos
from omiva.financeiro.rateio import ratear
from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import EstornoInformado
from omiva.pagamentos.gateways import PagamentoGateway
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import ParteRateio
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import StatusRepasse
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.models import Estorno
from omiva.pagamentos.models import Pagamento

logger = logging.getLogger(__name__)

# Situações em que a conta deixa os produtos do dono à venda (decisão 12 da
# #6: mesmo em verificação).
SITUACOES_QUE_VENDEM = (SituacaoRecebedor.PENDENTE, SituacaoRecebedor.ATIVA)


class ContaAusente(Exception):
    """Alguém do rateio não tem conta de recebimento no gateway da venda."""


class RepasseNaoPermitido(Exception):
    """A conta não está ativa, o valor é inválido ou passa do saldo
    disponível."""


def chave_externa(*partes) -> str:
    """Chave de idempotência enviada ao gateway numa operação que não é de
    um Pagamento (recebedor, repasse). O prefixo de
    PAGAMENTOS_IDEMPOTENCY_PREFIX isola os ambientes, como em
    `pagamentos.services.chave_idempotencia`."""
    return "-".join([settings.PAGAMENTOS_IDEMPOTENCY_PREFIX, *map(str, partes)])


# Rateio
# ------------------------------------------------------------------------------


def produtor_do_pedido(pedido):
    """O dono dos produtos do pedido. Todos os itens de um pedido são do
    mesmo produtor (decisão 14 da #6), porque o rateio tem um produtor só.

    Raises:
        RateioInvalido: o pedido não tem itens ou mistura produtores.
    """
    ids = set(pedido.itens.values_list("produto__produtor__usuario_id", flat=True))
    if len(ids) != 1:
        msg = "Todos os itens de um pedido precisam ser do mesmo produtor."
        raise RateioInvalido(msg)
    return get_user_model().objects.get(pk=ids.pop())


def calcular_para_preco(
    preco: Decimal,
    *,
    parcelas: int = 1,
    parcelas_sem_juros: int = 1,
    comissao_afiliado: int = 0,
) -> Calculo:
    """Rateio de uma venda de `preco` com as taxas atuais do painel. O
    parcelamento é sem juros (pagos pelo produtor) até `parcelas_sem_juros`
    parcelas; acima disso, o comprador paga os juros. `comissao_afiliado`
    é o percentual do afiliado (0 sem afiliado)."""
    configuracao = ConfiguracaoPagamentos.carregar()
    return calcular(
        preco_centavos=para_centavos(preco),
        parcelas=parcelas,
        sem_juros=1 < parcelas <= parcelas_sem_juros,
        juros_mensal=configuracao.juros_mensal,
        taxa_percentual=configuracao.taxa_percentual,
        taxa_fixa_centavos=para_centavos(configuracao.taxa_fixa),
        comissao_afiliado=comissao_afiliado,
    )


def calcular_para_pedido(
    pedido, *, parcelas: int = 1, com_afiliado: bool = True
) -> Calculo:
    """Rateio do pedido, com as parcelas sem juros e a comissão do afiliado
    gravadas nele no checkout. `com_afiliado=False`: a venda segue sem o
    afiliado, que não pode receber no gateway da cobrança (decisão 2 da
    #10), e a comissão fica com o produtor."""
    return calcular_para_preco(
        pedido.preco,
        parcelas=parcelas,
        parcelas_sem_juros=pedido.parcelas_sem_juros,
        comissao_afiliado=pedido.comissao_afiliado if com_afiliado else 0,
    )


@dataclass(frozen=True)
class OpcaoParcelamento:
    """Um parcelamento no cartão oferecido ao comprador, em reais."""

    parcelas: int
    valor_parcela: Decimal
    total: Decimal
    com_juros: bool


@dataclass(frozen=True)
class SimulacaoSemJuros:
    """Quanto o produtor recebe numa venda em `parcelas` sem juros (None:
    o preço não cobre os juros e a taxa nesse parcelamento)."""

    parcelas: int
    produtor: Decimal | None
    custo: Decimal | None


def simular_sem_juros(preco: Decimal, parcelas_max: int) -> list[SimulacaoSemJuros]:
    """Para o formulário do produto: em cada parcelamento de 2 até
    `parcelas_max`, quanto o produtor recebe se oferecê-lo sem juros e quanto
    isso custa a ele em relação à venda à vista (os juros que o comprador
    deixa de pagar)."""
    if preco is None or preco <= 0:
        return []
    try:
        a_vista = calcular_para_preco(preco).produtor_centavos
    except RateioInvalido:
        return []
    simulacoes = []
    for parcelas in range(2, parcelas_max + 1):
        try:
            calculo = calcular_para_preco(
                preco, parcelas=parcelas, parcelas_sem_juros=parcelas
            )
        except RateioInvalido:
            simulacoes.append(SimulacaoSemJuros(parcelas, None, None))
            continue
        simulacoes.append(
            SimulacaoSemJuros(
                parcelas,
                de_centavos(calculo.produtor_centavos),
                de_centavos(a_vista - calculo.produtor_centavos),
            )
        )
    return simulacoes


def opcoes_de_parcelamento(
    preco: Decimal,
    *,
    parcelas_sem_juros: int,
    parcelas_max: int,
    comissao_afiliado: int = 0,
) -> list[OpcaoParcelamento]:
    """Parcelamentos no cartão que o checkout oferece para `preco`: de 1 até
    `parcelas_max` (o máximo do gateway), menos os que o rateio não fecha
    (parte do produtor zerada pelos juros do sem juros e pela comissão do
    afiliado) e os de parcela abaixo do mínimo do painel. O à vista entra
    sempre que fecha."""
    minimo = para_centavos(ConfiguracaoPagamentos.carregar().valor_minimo_parcela)
    opcoes = []
    for parcelas in range(1, parcelas_max + 1):
        try:
            calculo = calcular_para_preco(
                preco,
                parcelas=parcelas,
                parcelas_sem_juros=parcelas_sem_juros,
                comissao_afiliado=comissao_afiliado,
            )
        except RateioInvalido:
            continue
        if parcelas > 1 and calculo.valor_parcela_centavos < minimo:
            continue
        opcoes.append(
            OpcaoParcelamento(
                parcelas=parcelas,
                valor_parcela=de_centavos(calculo.valor_parcela_centavos),
                total=de_centavos(calculo.total_centavos),
                com_juros=calculo.juros_centavos > 0 and not calculo.sem_juros,
            )
        )
    return opcoes


def registrar_rateio(
    pagamento: Pagamento, calculo: Calculo, produtor, afiliado=None
) -> Rateio:
    """Grava o rateio do Pagamento recém-criado, com as taxas do painel.
    `afiliado` é quem recebe `calculo.afiliado_centavos` (None sem
    afiliado)."""
    if bool(afiliado) != bool(calculo.afiliado_centavos):
        msg = "A comissão do rateio precisa de um afiliado, e o afiliado dela."
        raise RateioInvalido(msg)
    configuracao = ConfiguracaoPagamentos.carregar()
    return Rateio.objects.create(
        pagamento=pagamento,
        preco_centavos=calculo.preco_centavos,
        parcelas=calculo.parcelas,
        sem_juros=calculo.sem_juros,
        juros_centavos=calculo.juros_centavos,
        total_centavos=calculo.total_centavos,
        taxa_percentual=configuracao.taxa_percentual,
        taxa_fixa_centavos=para_centavos(configuracao.taxa_fixa),
        juros_mensal=configuracao.juros_mensal,
        plataforma_centavos=calculo.plataforma_centavos,
        produtor=produtor,
        produtor_centavos=calculo.produtor_centavos,
        afiliado=afiliado,
        afiliado_centavos=calculo.afiliado_centavos,
    )


def _contas_do_rateio(rateio: Rateio) -> dict[int, ContaRecebimento]:
    usuarios = [usuario_id for _, usuario_id, _ in rateio.partes() if usuario_id]
    return {
        conta.usuario_id: conta
        for conta in ContaRecebimento.objects.filter(
            provedor=rateio.pagamento.provedor, usuario_id__in=usuarios
        )
    }


def _parte(papel, usuario_id, centavos, contas) -> ParteRateio:
    if papel == Papel.PLATAFORMA:
        # A plataforma recebe na conta principal e paga as taxas do gateway
        # de dentro da taxa dela (decisão 2 da #6).
        return ParteRateio(
            papel=papel, id_recebedor="", centavos=centavos, paga_taxas=True
        )
    conta = contas.get(usuario_id)
    if conta is None:
        msg = f"Usuário #{usuario_id} ({papel}) sem conta de recebimento no gateway."
        raise ContaAusente(msg)
    return ParteRateio(papel=papel, id_recebedor=conta.id_externo, centavos=centavos)


def partes_para_gateway(rateio: Rateio) -> list[ParteRateio]:
    """As partes da cobrança no formato que o adaptador traduz para o
    split do provedor.

    Raises:
        ContaAusente: o produtor ou o afiliado não tem conta no gateway.
    """
    contas = _contas_do_rateio(rateio)
    return [
        _parte(papel, usuario_id, centavos, contas)
        for papel, usuario_id, centavos in rateio.partes()
    ]


def partes_do_estorno(pagamento: Pagamento, centavos: int) -> list[ParteRateio]:
    """Quanto de um estorno de `centavos` sai de cada recebedor: a mesma
    divisão que o livro-razão vai lançar quando o estorno for confirmado
    (proporcional ao que resta de cada parte, decisão 5 da #6)."""
    rateio = pagamento.rateio
    contas = _contas_do_rateio(rateio)
    plano = _planejar_reversao(pagamento, centavos)
    if plano:
        por_papel: dict[tuple[str, int | None], int] = {}
        for credito, valor in plano:
            chave = (credito.papel, credito.usuario_id)
            por_papel[chave] = por_papel.get(chave, 0) + valor
        itens = [
            (papel, usuario_id, valor)
            for (papel, usuario_id), valor in por_papel.items()
        ]
    else:
        # Pagamento sem lançamentos (aprovado antes do livro-razão): divide
        # pelo próprio rateio.
        partes = rateio.partes()
        valores = ratear(
            centavos,
            [valor for _, _, valor in partes],
            [papel == Papel.PLATAFORMA for papel, _, _ in partes],
        )
        itens = [
            (papel, usuario_id, valor)
            for (papel, usuario_id, _), valor in zip(partes, valores, strict=True)
        ]
    return [
        _parte(papel, usuario_id, valor, contas)
        for papel, usuario_id, valor in itens
        if valor
    ]


# Livro-razão: venda, estorno e contestação
# ------------------------------------------------------------------------------


def lancar_venda(pagamento: Pagamento, gateway: PagamentoGateway) -> int:
    """Credita a venda aprovada: um crédito por parte e por parcela, cada um
    liberado no mais tarde entre o fim da garantia do pedido e a liquidação
    da parcela informada pelo gateway (decisão 8 da #6; a garantia é do
    produto desde a #9). Registra a aprovação no Pagamento, se ainda não
    estava registrada. Idempotente.

    Returns:
        Quantos lançamentos foram criados (0 se já existiam ou se o
        Pagamento não tem rateio).
    """
    try:
        rateio = pagamento.rateio
    except Rateio.DoesNotExist:
        logger.warning(
            "Pagamento #%s aprovado sem rateio: nenhum lançamento no livro-razão.",
            pagamento.pk,
        )
        return 0

    pagamento.registrar_aprovacao()
    fim_garantia = pagamento.garantia_ate
    prazos = gateway.prazos_liquidacao(
        pagamento.meio, rateio.parcelas, pagamento.aprovado_em
    )

    lancamentos = []
    for papel, usuario_id, centavos in rateio.partes():
        for parcela, (valor, prazo) in enumerate(
            zip(dividir(centavos, len(prazos)), prazos, strict=True), start=1
        ):
            if valor:
                lancamentos.append(
                    Lancamento(
                        provedor=pagamento.provedor,
                        usuario_id=usuario_id,
                        papel=papel,
                        tipo=Lancamento.Tipo.VENDA,
                        centavos=valor,
                        liberado_em=max(fim_garantia, prazo),
                        parcela=parcela,
                        pagamento=pagamento,
                        chave=f"venda-{pagamento.pk}-{papel}-{parcela}",
                    )
                )
    return _gravar(lancamentos)


def _gravar(lancamentos: list[Lancamento]) -> int:
    """Grava os lançamentos cuja chave ainda não existe."""
    chaves = {lancamento.chave for lancamento in lancamentos}
    existentes = set(
        Lancamento.objects.filter(chave__in=chaves).values_list("chave", flat=True)
    )
    novos = [
        lancamento for lancamento in lancamentos if lancamento.chave not in existentes
    ]
    Lancamento.objects.bulk_create(novos)
    return len(novos)


def _restantes(pagamento: Pagamento) -> list[tuple[Lancamento, int]]:
    """Créditos de venda do Pagamento e quanto ainda resta de cada um,
    descontados os estornos e contestações já lançados."""
    creditos = (
        pagamento.lancamentos.filter(tipo=Lancamento.Tipo.VENDA)
        .annotate(revertido=Coalesce(Sum("debitos__centavos"), 0))
        .order_by("pk")
    )
    return [
        (credito, credito.centavos + credito.revertido)
        for credito in creditos
        if credito.centavos + credito.revertido > 0
    ]


def _planejar_reversao(
    pagamento: Pagamento, centavos: int
) -> list[tuple[Lancamento, int]]:
    """Divide uma reversão de `centavos` entre os créditos que restam, na
    proporção de cada um. O centavo de arredondamento sai primeiro da
    plataforma, como na venda."""
    restantes = _restantes(pagamento)
    valores = ratear(
        centavos,
        [resta for _, resta in restantes],
        [credito.papel == Papel.PLATAFORMA for credito, _ in restantes],
    )
    return [
        (credito, valor)
        for (credito, _), valor in zip(restantes, valores, strict=True)
        if valor
    ]


def _lancar_reversao(
    pagamento: Pagamento,
    centavos: int,
    *,
    tipo: str,
    chave_base: str,
    estorno: Estorno | None = None,
) -> int:
    """Debita `centavos` dos créditos da venda. Um débito de crédito ainda
    não liberado sai do "a liberar" na mesma data; de crédito já liberado,
    sai do disponível agora (o saldo pode ficar negativo, decisão 6 da #6)."""
    agora = timezone.now()
    lancamentos = [
        Lancamento(
            provedor=credito.provedor,
            usuario_id=credito.usuario_id,
            papel=credito.papel,
            tipo=tipo,
            centavos=-valor,
            liberado_em=max(credito.liberado_em, agora),
            parcela=credito.parcela,
            pagamento=pagamento,
            estorno=estorno,
            credito=credito,
            chave=f"{chave_base}-{credito.pk}",
        )
        for credito, valor in _planejar_reversao(pagamento, centavos)
    ]
    return _gravar(lancamentos)


def estornado_centavos(pagamento: Pagamento) -> int:
    return pagamento.estornos.aggregate(total=Coalesce(Sum("centavos"), 0))["total"]


def registrar_estorno(
    pagamento: Pagamento, informado: EstornoInformado
) -> Estorno | None:
    """Registra um estorno confirmado pelo provedor (parcial ou total) e
    debita cada parte na proporção da venda (decisões 5 e 7 da #6). O
    Pagamento continua APROVADO num estorno parcial: quem muda o status é
    `aplicar_status`. Idempotente pelo id do estorno no provedor.

    Returns:
        O Estorno, ou None se não havia mais nada a estornar.
    """
    existente = pagamento.estornos.filter(id_externo=informado.id_externo).first()
    if existente is not None:
        return existente
    restante = para_centavos(pagamento.valor) - estornado_centavos(pagamento)
    if restante <= 0 or informado.centavos <= 0:
        return None
    if informado.centavos > restante:
        logger.error(
            "Estorno %s do pagamento #%s informa %s centavos, mais do que resta (%s). "
            "Registrado só o que resta; confira no provedor.",
            informado.id_externo,
            pagamento.pk,
            informado.centavos,
            restante,
        )
    estorno = Estorno.objects.create(
        pagamento=pagamento,
        id_externo=informado.id_externo,
        centavos=min(informado.centavos, restante),
    )
    _lancar_reversao(
        pagamento,
        estorno.centavos,
        tipo=Lancamento.Tipo.ESTORNO,
        chave_base=f"estorno-{estorno.pk}",
        estorno=estorno,
    )
    return estorno


def registrar_estorno_total(pagamento: Pagamento) -> Estorno | None:
    """Efeito de ESTORNADO: registra o que faltava estornar (o evento pode
    não ter identificado o estorno) e debita o restante de cada parte."""
    restante = para_centavos(pagamento.valor) - estornado_centavos(pagamento)
    if restante <= 0 or pagamento.estornos.filter(total=True).exists():
        return None
    estorno = Estorno.objects.create(pagamento=pagamento, centavos=restante, total=True)
    _lancar_reversao(
        pagamento,
        restante,
        tipo=Lancamento.Tipo.ESTORNO,
        chave_base=f"estorno-{estorno.pk}",
        estorno=estorno,
    )
    return estorno


def lancar_chargeback(pagamento: Pagamento) -> int:
    """Efeito de CHARGEBACK: debita tudo o que resta de cada parte. Produtor
    e afiliado respondem na proporção das partes; a plataforma, só pela
    dela (decisão 6 da #6)."""
    restante = sum(resta for _, resta in _restantes(pagamento))
    return _lancar_reversao(
        pagamento,
        restante,
        tipo=Lancamento.Tipo.CHARGEBACK,
        chave_base=f"chargeback-{pagamento.pk}",
    )


# Saldo
# ------------------------------------------------------------------------------


@dataclass(frozen=True)
class SaldoLivro:
    """Saldo pelo livro-razão, em centavos."""

    disponivel_centavos: int
    a_liberar_centavos: int

    @property
    def total_centavos(self) -> int:
        return self.disponivel_centavos + self.a_liberar_centavos


def saldo(
    usuario, provedor: str, *, papel: str | None = None, agora: datetime | None = None
) -> SaldoLivro:
    """Disponível (liberado até `agora`) e a liberar do usuário no gateway.
    Com `papel`, só o que ele ganhou como produtor ou como afiliado (o
    repasse, que sai do saldo todo, fica de fora)."""
    agora = agora or timezone.now()
    lancamentos = Lancamento.objects.filter(usuario=usuario, provedor=provedor)
    if papel is not None:
        lancamentos = lancamentos.filter(papel=papel)
    somas = lancamentos.aggregate(
        disponivel=Coalesce(Sum("centavos", filter=Q(liberado_em__lte=agora)), 0),
        a_liberar=Coalesce(Sum("centavos", filter=Q(liberado_em__gt=agora)), 0),
    )
    return SaldoLivro(somas["disponivel"], somas["a_liberar"])


# Contas de recebimento
# ------------------------------------------------------------------------------


def conta_que_vende(usuario_id: int, provedor: str) -> bool:
    return ContaRecebimento.objects.filter(
        usuario_id=usuario_id, provedor=provedor, situacao__in=SITUACOES_QUE_VENDEM
    ).exists()


def criar_conta_recebimento(usuario, provedor: str) -> ContaRecebimento:
    """Cria o recebedor do usuário no gateway e grava a conta. Se já
    existe, devolve a existente sem chamar o gateway.

    Raises:
        RecebedorFalhou: o gateway recusou ou falhou.
    """
    existente = ContaRecebimento.objects.filter(
        usuario=usuario, provedor=provedor
    ).first()
    if existente is not None:
        return existente
    recebedor = obter_gateway(provedor).criar_recebedor(
        usuario, chave=chave_externa("recebedor", usuario.pk)
    )
    conta, _ = ContaRecebimento.objects.get_or_create(
        usuario=usuario,
        provedor=provedor,
        defaults={"id_externo": recebedor.id_externo, "situacao": recebedor.situacao},
    )
    logger.info(
        "Conta de recebimento criada: usuário #%s no gateway %s (%s).",
        usuario.pk,
        provedor,
        conta.situacao,
    )
    return conta


def atualizar_conta(provedor: str, id_externo: str, situacao: str) -> bool:
    """Grava a situação informada pelo gateway (webhook ou consulta).

    Returns:
        True se mudou.
    """
    conta = ContaRecebimento.objects.filter(
        provedor=provedor, id_externo=id_externo
    ).first()
    if conta is None:
        logger.warning(
            "Recebedor %r do gateway %s não corresponde a nenhuma conta.",
            id_externo,
            provedor,
        )
        return False
    if conta.situacao == situacao:
        return False
    logger.info(
        "Conta de recebimento #%s (%s): %s -> %s.",
        conta.pk,
        provedor,
        conta.situacao,
        situacao,
    )
    conta.situacao = situacao
    conta.save(update_fields=["situacao", "data_atualizacao"])
    return True


def consultar_conta(conta: ContaRecebimento) -> bool:
    """Consulta a situação da conta no gateway e grava a que vier.

    Returns:
        True se a situação mudou.

    Raises:
        ConsultaFalhou: o gateway não respondeu.
    """
    recebedor = obter_gateway(conta.provedor).consultar_recebedor(conta.id_externo)
    mudou = atualizar_conta(conta.provedor, conta.id_externo, recebedor.situacao)
    if mudou:
        conta.refresh_from_db()
    return mudou


def sincronizar_conta(conta: ContaRecebimento) -> ContaRecebimento:
    """Consulta a situação da conta no gateway; uma falha de consulta só é
    logada (a tela mostra a situação gravada)."""
    try:
        consultar_conta(conta)
    except ConsultaFalhou:
        logger.warning(
            "Falha ao consultar o recebedor da conta #%s.", conta.pk, exc_info=True
        )
    return conta


def contagem_produtores_com_conta(provedor: str) -> tuple[int, int]:
    """(produtores ativos com conta que vende em `provedor`, produtores
    ativos), para o aviso do painel ao trocar o gateway padrão."""
    from omiva.usuarios.models import Produtor

    produtores = Produtor.objects.filter(usuario__is_active=True)
    com_conta = produtores.filter(
        usuario__contas_recebimento__provedor=provedor,
        usuario__contas_recebimento__situacao__in=SITUACOES_QUE_VENDEM,
    )
    return com_conta.count(), produtores.count()


def recebedores_sem_conta(provedor: str) -> set[int]:
    """Ids de quem recebe e ainda não tem conta em `provedor`, para a troca
    do gateway padrão: produtores ativos e afiliados ativos com afiliação
    aprovada e dados cadastrais (#10)."""
    from omiva.afiliados.models import Afiliacao
    from omiva.usuarios.models import Produtor

    produtores = (
        Produtor.objects.filter(usuario__is_active=True)
        .exclude(usuario__contas_recebimento__provedor=provedor)
        .values_list("usuario_id", flat=True)
    )
    afiliados = (
        Afiliacao.objects.filter(
            status=Afiliacao.Status.APROVADA,
            usuario__is_active=True,
            usuario__dados_cadastrais__isnull=False,
        )
        .exclude(usuario__contas_recebimento__provedor=provedor)
        .values_list("usuario_id", flat=True)
    )
    return set(produtores) | set(afiliados)


# Repasse
# ------------------------------------------------------------------------------


def solicitar_repasse(usuario, provedor: str, centavos: int, *, chave: str) -> Repasse:
    """Saque pedido pelo recebedor (#9): sai `centavos` do saldo disponível
    dele. A taxa por saque do painel é paga por ele, descontada do valor:
    o gateway transfere `centavos` menos a taxa e cobra a taxa do saldo.

    Debita o saldo na hora (o repasse e a taxa); se o gateway avisar depois
    que o repasse falhou, `atualizar_repasse` devolve os dois. Idempotente
    por `chave`: repetir o pedido devolve o mesmo Repasse.

    Raises:
        RepasseNaoPermitido: conta não ativa, valor abaixo do saque mínimo
            ou acima do disponível.
        RepasseFalhou: o gateway recusou ou falhou (nada é gravado).
    """
    with transaction.atomic():
        conta = (
            ContaRecebimento.objects.select_for_update()
            .filter(usuario=usuario, provedor=provedor)
            .first()
        )
        if conta is None or not conta.pode_receber_repasse:
            msg = "A conta de recebimento não está ativa."
            raise RepasseNaoPermitido(msg)
        existente = Repasse.objects.filter(chave=chave).first()
        if existente is not None:
            return existente
        configuracao = ConfiguracaoPagamentos.carregar()
        minimo = para_centavos(configuracao.saque_minimo)
        taxa = para_centavos(configuracao.taxa_saque)
        disponivel = saldo(usuario, provedor).disponivel_centavos
        if centavos > disponivel:
            msg = "O valor passa do saldo disponível para saque."
            raise RepasseNaoPermitido(msg)
        if centavos < minimo or centavos <= taxa:
            valor = f"{configuracao.saque_minimo:.2f}".replace(".", ",")
            msg = f"O saque mínimo é R$ {valor}."
            raise RepasseNaoPermitido(msg)

        repasse = Repasse.objects.create(
            usuario=usuario,
            provedor=provedor,
            centavos=centavos - taxa,
            taxa_centavos=taxa,
            chave=chave,
        )
        debitos = [(Lancamento.Tipo.REPASSE, repasse.centavos, "repasse")]
        if taxa:
            debitos.append((Lancamento.Tipo.TAXA_REPASSE, taxa, "repasse-taxa"))
        _gravar(
            [
                Lancamento(
                    provedor=provedor,
                    usuario=usuario,
                    tipo=tipo,
                    centavos=-valor,
                    liberado_em=timezone.now(),
                    repasse=repasse,
                    chave=f"{prefixo}-{repasse.pk}",
                )
                for tipo, valor, prefixo in debitos
            ]
        )
        criado = obter_gateway(provedor).criar_repasse(
            conta.id_externo, repasse.centavos, chave=chave_externa("repasse", chave)
        )
        repasse.id_externo = criado.id_externo
        repasse.status = criado.status
        repasse.save(update_fields=["id_externo", "status", "data_atualizacao"])
        if criado.status == StatusRepasse.FALHOU:
            _devolver_repasse(repasse)
    _avisar_repasse(repasse)
    return repasse


def _devolver_repasse(repasse: Repasse) -> None:
    """Repasse que falhou: o valor e a taxa voltam ao disponível."""
    _gravar(
        [
            Lancamento(
                provedor=repasse.provedor,
                usuario_id=repasse.usuario_id,
                tipo=Lancamento.Tipo.REPASSE_DEVOLVIDO,
                centavos=repasse.centavos + repasse.taxa_centavos,
                liberado_em=timezone.now(),
                repasse=repasse,
                chave=f"repasse-devolvido-{repasse.pk}",
            )
        ]
    )


def _avisar_repasse(repasse: Repasse) -> None:
    """E-mail ao recebedor com a situação do saque, depois do commit."""
    # Import tardio: financeiro.tasks importa este módulo.
    from omiva.financeiro.tasks import enviar_email_repasse

    agendar_email(enviar_email_repasse, repasse.pk, repasse.status)


def atualizar_repasse(provedor: str, id_externo: str, status: str) -> bool:
    """Grava o status informado pelo gateway. Um repasse que falhou devolve
    o valor ao saldo disponível. Concluído e falho são finais.

    Returns:
        True se mudou.
    """
    with transaction.atomic():
        repasse = (
            Repasse.objects.select_for_update()
            .filter(provedor=provedor, id_externo=id_externo)
            .first()
        )
        if repasse is None:
            logger.warning(
                "Repasse %r do gateway %s não encontrado.", id_externo, provedor
            )
            return False
        if repasse.status == status or repasse.status != StatusRepasse.PENDENTE:
            return False
        repasse.status = status
        repasse.save(update_fields=["status", "data_atualizacao"])
        if status == StatusRepasse.FALHOU:
            _devolver_repasse(repasse)
    _avisar_repasse(repasse)
    return True


# Conferência diária
# ------------------------------------------------------------------------------


def conferir_saldos() -> dict[str, int]:
    """Compara o saldo de cada conta no gateway (disponível + a liberar) com
    o do livro-razão. Cada diferença vira uma DivergenciaSaldo, e a equipe
    (ADMINS) recebe um e-mail com todas (decisão 11 da #6) e as acompanha
    em /equipe/divergencias/ (#11). Uma falha de consulta não aborta a
    conferência.
    """
    contas = (
        ContaRecebimento.objects.filter(provedor__in=list(GATEWAYS))
        .select_related("usuario")
        .order_by("pk")
    )
    resultado = {"verificadas": 0, "divergentes": 0, "falhas": 0}
    divergencias = []
    for conta in contas:
        try:
            no_gateway = obter_gateway(conta.provedor).consultar_saldo(conta.id_externo)
        except ConsultaFalhou:
            resultado["falhas"] += 1
            logger.warning(
                "Conferência: falha ao consultar o saldo da conta #%s; seguindo.",
                conta.pk,
                exc_info=True,
            )
            continue
        resultado["verificadas"] += 1
        no_livro = saldo(conta.usuario, conta.provedor)
        if no_gateway.total_centavos != no_livro.total_centavos:
            divergencias.append(
                DivergenciaSaldo.objects.create(
                    conta=conta,
                    saldo_gateway_centavos=no_gateway.total_centavos,
                    saldo_livro_centavos=no_livro.total_centavos,
                )
            )
    resultado["divergentes"] = len(divergencias)
    if divergencias:
        _avisar_divergencias(divergencias)
    return resultado


@transaction.atomic
def conferir_divergencia(
    divergencia: DivergenciaSaldo, nota: str, *, por
) -> DivergenciaSaldo:
    """Marca a divergência como conferida pela equipe, com a nota do que
    foi achado. É definitivo: se o saldo voltar a divergir, a conferência
    diária cria outra."""
    nota = nota.strip()
    if not nota:
        msg = "Escreva o que foi conferido."
        raise ValidationError(msg)
    divergencia = DivergenciaSaldo.objects.select_for_update().get(pk=divergencia.pk)
    if divergencia.conferida_em is not None:
        msg = "Esta divergência já foi conferida."
        raise ValidationError(msg)
    divergencia.conferida_em = timezone.now()
    divergencia.conferida_por = por
    divergencia.nota = nota
    divergencia.save(update_fields=["conferida_em", "conferida_por", "nota"])
    return divergencia


def _avisar_divergencias(divergencias: list[DivergenciaSaldo]) -> None:
    linhas = [
        f"- Conta #{d.conta_id} ({d.conta.usuario.email}, {d.conta.provedor}): "
        f"gateway {d.saldo_gateway_centavos} centavos, livro-razão "
        f"{d.saldo_livro_centavos} centavos (diferença {d.diferenca_centavos})"
        for d in divergencias
    ]
    assunto = f"Conferência de saldo: {len(divergencias)} conta(s) com divergência"
    mensagem = "\n".join(
        [
            "A conferência diária achou contas cujo saldo no gateway difere do "
            "livro-razão. Confira no gateway antes do próximo repasse:",
            "",
            *linhas,
        ]
    )
    # WARNING, não ERROR: em produção um ERROR já vira e-mail para ADMINS
    # pelo LOGGING, e a equipe receberia o aviso duas vezes.
    logger.warning("%s\n%s", assunto, mensagem)

    def _enviar():
        try:
            mail_admins(assunto, mensagem)
        except Exception:
            logger.exception("Falha ao enviar o aviso de divergência de saldo.")

    transaction.on_commit(_enviar)
