// Telas de "pagamento em processamento" (página do pedido e página de
// retorno, issue #210). O contêiner com data-status-pagamento-url consulta
// o endpoint de status (PedidoStatusPagamentoView, que só lê o banco) e,
// quando o webhook aprova ou recusa o pagamento, troca o painel visível
// ([data-status-pagamento="pendente|aprovado|recusado"]) sem recarregar.
//
// A espera aumenta a cada consulta até INTERVALO_MAXIMO_MS e para em
// TEMPO_MAXIMO_MS (boleto pode levar 1 dia útil): aí aparece o aviso
// [data-status-pagamento-esgotado]. Com a aba oculta não há consulta; ao
// voltar para ela, consulta na hora.

const INTERVALO_INICIAL_MS = 3000
const INTERVALO_MAXIMO_MS = 30000
const TEMPO_MAXIMO_MS = 15 * 60 * 1000

document.querySelectorAll('[data-status-pagamento-url]').forEach((container) => {
  const url = container.dataset.statusPagamentoUrl
  const inicio = Date.now()
  let intervalo = INTERVALO_INICIAL_MS
  let timer = null
  let consultando = false
  let encerrado = false

  const mostrar = (status) => {
    container.querySelectorAll('[data-status-pagamento]').forEach((painel) => {
      painel.classList.toggle('d-none', painel.dataset.statusPagamento !== status)
    })
  }

  const encerrar = (status) => {
    encerrado = true
    clearTimeout(timer)
    if (status === 'pendente') {
      container
        .querySelectorAll('[data-status-pagamento-esgotado]')
        .forEach((aviso) => aviso.classList.remove('d-none'))
    }
    mostrar(status)
  }

  const agendar = () => {
    if (encerrado || document.hidden) {
      return
    }
    if (Date.now() - inicio >= TEMPO_MAXIMO_MS) {
      encerrar('pendente')
      return
    }
    timer = setTimeout(consultar, intervalo)
    intervalo = Math.min(intervalo * 2, INTERVALO_MAXIMO_MS)
  }

  const consultar = async () => {
    if (encerrado || consultando) {
      return
    }
    consultando = true
    clearTimeout(timer)
    try {
      const resposta = await fetch(url, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
      })
      if (resposta.status >= 500) {
        // Instabilidade passageira: tenta de novo no próximo intervalo.
        return
      }
      // 404 ou 429 (rate limit): consultar de novo não vai ajudar.
      if (!resposta.ok) {
        encerrar('pendente')
        return
      }
      // Sessão expirada redireciona para o login, que não é JSON: o
      // SyntaxError cai no catch e também encerra.
      const { status } = await resposta.json()
      if (status === 'aprovado' || status === 'recusado') {
        encerrar(status)
      }
    } catch (erro) {
      if (erro instanceof SyntaxError) {
        encerrar('pendente')
      }
      // Erro de rede: tenta de novo no próximo intervalo.
    } finally {
      consultando = false
      agendar()
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(timer)
    } else {
      consultar()
    }
  })

  agendar()
})
